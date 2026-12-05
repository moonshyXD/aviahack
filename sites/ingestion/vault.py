from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ingestion.domain import Document, Edition, Fragment, Observation, SourceEvent
from ingestion.references import REFERENCE_EXTRACTOR_VERSION, extract_references
from ingestion.repository import record_observation


class Vault:
    def __init__(self, conn, bucket: str):
        self.conn = conn
        self.bucket = bucket

    def legacy_events(self):
        rows = self.conn.execute(
            """SELECT o.* FROM corpus.bootstrap_observations o WHERE NOT EXISTS (
                 SELECT 1 FROM rv.capture c WHERE c.record_source = o.source
                 AND c.source_event_key = 'bootstrap/' || o.fingerprint)"""
        ).fetchall()
        for row in rows:
            key = "bootstrap/" + row.pop("fingerprint")
            received = row.pop("last_received_at")
            first = row.pop("first_received_at")
            if row["downloaded_at"] is not None:
                row["downloaded_at"] = row["downloaded_at"].isoformat()
            yield SourceEvent(key, Observation(**row), received, first)

    def already_loaded(self, event: SourceEvent) -> bool:
        row = self.conn.execute(
            """SELECT c.observed_at, c.source_reference, c.source_event_key, c.record_source, r.fingerprint,
                      a.role, encode(a.artifact_sha,'hex') AS sha
               FROM rv.capture c JOIN rv.l_capture_artifact a USING(capture_id)
               LEFT JOIN corpus.vault_receipts r USING(capture_id)
               WHERE c.capture_id = %s""", (event.capture_id,),
        ).fetchall()
        if not row:
            return False
        obs = event.observation
        expected = {"catalog" if obs.source == "easa-catalog" else "original": obs.file_sha256}
        if obs.card_sha256:
            expected["card"] = obs.card_sha256
        identity = row[0]
        if (identity["fingerprint"] != obs.fingerprint or identity["observed_at"] != event.received or identity["source_reference"] != obs.reference
                or identity["source_event_key"] != event.key or identity["record_source"] != obs.source
                or {item["role"]: item["sha"] for item in row} != expected):
            raise ValueError(f"Conflicting capture: {event.key}")
        return True

    def store(self, event: SourceEvent, doc: Document, version: Edition | None, parser: str, parts: list[Fragment]) -> None:
        q = self.conn.execute
        cap = event.capture_id
        q("""INSERT INTO rv.capture(capture_id,record_source,source_event_key,source_reference,observed_at,
                                    source_first_seen_at,source_last_seen_at)
             VALUES (%s,%s,%s,%s,%s,%s,%s)""",
          (cap, doc.source, event.key, doc.reference, event.received, event.first_seen,
           event.received if event.first_seen else None))
        ed = None
        if version:
            keys = (version.namespace, version.code, version.version)
            q("""INSERT INTO rv.h_document(namespace,document_code,record_source)
                 VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (*keys[:2], doc.source))
            q("""INSERT INTO rv.h_edition(namespace,document_code,edition_key,record_source)
                 VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (*keys, doc.source))
            ed = q("SELECT rv.hk('edition',%s,%s,%s) AS ed", keys).fetchone()["ed"]
        role = "original" if version else "catalog"
        self.artifact(event, doc.file, role, doc.filename, doc.file_url, ed)
        if doc.card:
            self.artifact(event, doc.card, "card", doc.reference + ".html", doc.card_url, ed)
        if version:
            evidence = doc.card or doc.file
            q("""INSERT INTO rv.s_edition(edition_hk,capture_id,evidence_sha,evidence_role,title,document_type,
                                          issued_on,effective_from,technical_metadata)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
              (ed, cap, bytes.fromhex(evidence.digest), "card" if doc.card else "original", doc.title,
               "airworthiness_directive" if doc.source == "easa" else None,
               version.issued, version.effective, Jsonb(version.metadata)))
            self.fragments(ed, cap, doc.file.digest, parser, parts)
        q("INSERT INTO corpus.vault_receipts VALUES (%s,%s)", (cap,event.observation.fingerprint))
        if event.first_seen is None:
            record_observation(self.conn, event.observation, event.received)

    def artifact(self, event, original, role, filename, url, edition_key):
        sha = bytes.fromhex(original.digest)
        self.conn.execute("""INSERT INTO rv.h_artifact(artifact_sha,byte_count,record_source)
                             VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                          (sha, len(original.data), event.observation.source))
        self.conn.execute("""INSERT INTO rv.l_capture_artifact(capture_id,artifact_sha,role,source_filename,
                            source_url,s3_bucket,s3_key,media_type,language_code,downloaded_at)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                          (event.capture_id, sha, role, filename, url, self.bucket, original.key,
                           original.content_type, "en" if event.observation.source == "easa" else None,
                           event.observation.downloaded_at))
        if edition_key is not None:
            self.conn.execute("""INSERT INTO rv.l_edition_artifact(edition_hk,capture_id,artifact_sha,role)
                                 VALUES (%s,%s,%s,%s)""", (edition_key,event.capture_id,sha,role))

    def fragments(self, ed, cap, digest: str, parser: str, parts: list[Fragment]):
        sha = bytes.fromhex(digest)
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO corpus.text_extraction (artifact_sha, parser_version, fragment_count)
                           VALUES (%s, %s, %s) ON CONFLICT DO NOTHING""", (sha, parser, len(parts)))
            if not parts:
                return
            cur.executemany("""INSERT INTO rv.fragment(artifact_sha,parser_version,locator_key,address,source_text)
                               VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            [(sha,parser,p.locator,Jsonb(p.address),p.text) for p in parts])
            cur.execute("""INSERT INTO rv.l_edition_fragment
                           SELECT %s,%s,artifact_sha,'original',parser_version,fragment_hk FROM rv.fragment
                           WHERE artifact_sha=%s AND parser_version=%s""", (ed,cap,sha,parser))

    def backfill_references(self) -> None:
        """Extract from retained originals within the caller's publication transaction."""
        version = REFERENCE_EXTRACTOR_VERSION
        with self.conn.cursor(name="pending_reference_extractions") as rows:
            rows.execute("""SELECT DISTINCT e.namespace, e.document_code, e.edition_key,
                                      f.edition_hk, f.capture_id, f.artifact_sha, f.role, f.parser_version
                            FROM rv.l_edition_fragment f JOIN rv.h_edition e USING (edition_hk)
                            WHERE f.role = 'original' AND NOT EXISTS (
                                SELECT 1 FROM corpus.reference_extraction x
                                WHERE (x.source_edition, x.capture_id, x.artifact_sha, x.role, x.parser_version,
                                       x.extractor_version) =
                                      (f.edition_hk, f.capture_id, f.artifact_sha, f.role, f.parser_version, %s)
                            )
                            ORDER BY f.edition_hk, f.capture_id, f.artifact_sha, f.role, f.parser_version""", (version,))
            for row in rows:
                edition = Edition(row["namespace"], row["document_code"], row["edition_key"], None, None, {})
                provenance = (row["edition_hk"], row["capture_id"], row["artifact_sha"], row["role"], row["parser_version"])
                self._store_references(edition, provenance, version)

    def _store_references(self, edition: Edition, provenance: tuple, version: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO corpus.reference_extraction
                           (source_edition, capture_id, artifact_sha, role, parser_version, extractor_version)
                           VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING 1""",
                        (*provenance, version))
            if cur.fetchone() is None:
                return
            fragments = cur.execute("""SELECT f.fragment_hk, f.locator_key, f.address, f.source_text
                                       FROM rv.l_edition_fragment l JOIN rv.fragment f USING (fragment_hk)
                                       WHERE (l.edition_hk, l.capture_id, l.artifact_sha, l.role, l.parser_version)
                                             = (%s,%s,%s,%s,%s)
                                       ORDER BY CASE
                                           WHEN jsonb_typeof(f.address->'page') = 'number' THEN (f.address->>'page')::numeric
                                           WHEN jsonb_typeof(f.address->'line') = 'number' THEN (f.address->>'line')::numeric
                                           WHEN jsonb_typeof(f.address->'paragraph') = 'number' THEN (f.address->>'paragraph')::numeric
                                       END, f.locator_key""", provenance).fetchall()
            parts = [Fragment(row["locator_key"], row["address"], row["source_text"]) for row in fragments]
            references = extract_references(edition, parts)
            if not references:
                return
            fragment_ids = {row["locator_key"]: row["fragment_hk"] for row in fragments}
            quotes = [(fragment_ids[ref.fragment_locator], ref.start_char, ref.end_char) for ref in references]
            cur.executemany("""INSERT INTO rv.quote (fragment_hk, start_char, end_char)
                               VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", quotes)
            cur.executemany("""INSERT INTO rv.l_reference
                               (source_edition, capture_id, artifact_sha, role, parser_version, fragment_hk,
                                quote_hk, relation_kind, target_literal)
                               SELECT %s,%s,%s,%s,%s,q.fragment_hk,q.quote_hk,%s,%s FROM rv.quote q
                               WHERE (q.fragment_hk, q.start_char, q.end_char) = (%s,%s,%s)
                               ON CONFLICT DO NOTHING""",
                            [(*provenance, ref.kind, ref.target_literal, *quote)
                             for ref, quote in zip(references, quotes, strict=True)])
            cur.executemany("""INSERT INTO rv.s_reference_target
                               (source_edition, capture_id, artifact_sha, role, parser_version, quote_hk, relation_kind,
                                target_literal, extractor_version, target_namespace, target_code,
                                target_edition_key, target_locator_key)
                               SELECT %s,%s,%s,%s,%s,q.quote_hk,%s,%s,%s,%s,%s,%s,%s FROM rv.quote q
                               WHERE (q.fragment_hk, q.start_char, q.end_char) = (%s,%s,%s)
                               ON CONFLICT DO NOTHING""",
                            [(*provenance, ref.kind, ref.target_literal, version, ref.target_namespace, ref.target_code,
                              ref.target_edition_key, ref.target_locator_key, *quote)
                             for ref, quote in zip(references, quotes, strict=True)])


def search_materials(dsn: str):
    query = Path(__file__).with_name("search_materials.sql").read_text()
    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.cursor(name="corpus_fragments") as rows:
        rows.execute(query)
        yield from rows
