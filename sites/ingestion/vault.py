from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ingestion.domain import Document, Edition, Fragment, Observation, SourceEvent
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


def search_materials(dsn: str):
    query = Path(__file__).with_name("search_materials.sql").read_text()
    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.cursor(name="corpus_fragments") as rows:
        rows.execute(query)
        yield from rows
