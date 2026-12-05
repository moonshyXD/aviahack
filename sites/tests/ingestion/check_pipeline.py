from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
import requests
from pypdf import PdfWriter

from check_storage import IsolatedStorage
from ingestion import runtime
from ingestion.domain import Capture, Document, Original
from ingestion.search import CorpusSearch
from ingestion.vault import search_materials


def install_vault(dsn):
    root = Path(__file__).resolve().parents[2]
    with psycopg.connect(dsn) as conn:
        for path in ("service/design/data_vault.sql", "ingestion/vault_delivery.sql",
                     "ingestion/artifact_history.sql", "ingestion/references_delivery.sql"):
            conn.execute((root / path).read_text())


class PipelineChecks(IsolatedStorage):
    def test_delivery_and_publication(self):
        original = Document(source="manual", number="T", reference="T.txt", filename="T.txt",
                            title="A", file=Original(b"Version 1\nOriginal text A"))
        changed = Document(source="manual", number="T", reference="T.txt", filename="T.txt",
                           title="B", file=Original(b"Version 1\nChanged text B"))
        install_vault(self.dsn)

        self.archive.collect("failed-run", "bad", lambda: changed)
        legacy_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
        pending = self.archive.stage(Capture(original, legacy_time))
        self.archive.prepare_legacy()
        with patch.object(runtime, "archive", return_value=self.archive), patch.dict(os.environ, {"CORPUS_DATABASE_URL": self.dsn}):
            self.assertEqual(runtime.update_vault("other-run"), 1)
            with psycopg.connect(self.dsn) as conn:
                row, = conn.execute("SELECT capture_id, observed_at FROM rv.capture").fetchall()
                self.assertEqual(row[0].hex, Path(pending).stem)
                self.assertEqual(row[1], legacy_time)
            with patch.object(self.archive, "put", side_effect=ConnectionError):
                with self.assertRaises(ConnectionError):
                    self.archive.collect("run-A", "T", lambda: original)
            event = self.archive.collect("run-A", "T", lambda: self.fail("unexpected fetch after interrupted S3 write"))
            self.assertEqual(event.observation.file_sha256, original.file.digest)
            with patch("ingestion.vault.record_observation", side_effect=ConnectionError):
                with self.assertRaises(ConnectionError):
                    runtime.update_vault("run-A")
            with psycopg.connect(self.dsn) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM rv.capture").fetchone()[0], 1)
            for run, doc in (("run-A", original), ("run-B", changed), ("return-A", original)):
                self.archive.collect(run, "T", lambda: doc)
                self.assertEqual(runtime.update_vault(run), 1)
                self.assertEqual(runtime.update_vault(run), 0)

        with psycopg.connect(self.dsn) as conn:
            captures, = conn.execute("SELECT count(*) FROM rv.capture").fetchone()
            self.assertEqual(captures, 4)
            self.assertEqual(conn.execute("SELECT count(*) FROM corpus.observations").fetchone()[0], 2)
            columns = conn.execute("SELECT title FROM rv.s_edition_scd2 ORDER BY valid_from").fetchall()
            self.assertEqual(columns, [("A",), ("B",), ("A",)])

        endpoint = os.environ["CORPUS_SEARCH_URL"]
        alias = "ingest-check-" + uuid4().hex
        index = CorpusSearch(endpoint, alias)
        materials = list(search_materials(self.dsn))
        self.assertEqual({(r["artifact_sha"], r["latest_observed"]) for r in materials},
                         {(original.file.digest, True), (changed.file.digest, False)})
        self.assertEqual(index.publish(materials), len(materials))
        visible = requests.get(f"{endpoint}/_alias/{alias}", timeout=10).json()
        old_index, = visible
        self.addCleanup(requests.delete, f"{endpoint}/{old_index}", timeout=10)
        corrupt = dict(materials[-1], address="invalid", unknown_mapping_field=True)
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            index.publish([materials[0], corrupt])
        self.assertEqual(requests.get(f"{endpoint}/_alias/{alias}", timeout=10).json(), visible)
        self.assertEqual(index.publish(materials), len(materials))
        new_index, = requests.get(f"{endpoint}/_alias/{alias}", timeout=10).json()
        self.addCleanup(requests.delete, f"{endpoint}/{new_index}", timeout=10)
        self.assertNotEqual(old_index, new_index)
        hits = requests.get(f"{endpoint}/{alias}/_search", timeout=10).json()["hits"]["hits"]
        actual = {hit["_id"]: hit["_source"] for hit in hits}
        self.assertEqual(actual, {r["id"]: {k:v for k,v in r.items() if k != "id"} for r in materials})


class ReferenceDeliveryChecks(IsolatedStorage):
    def test_text_references_resolve_after_target_import_and_keep_the_original_url(self):
        source_text = "Работы выполнять в соответствии со стандартом А."
        source = Document(
            source="manual", number="I82", reference="I82.txt", filename="I82.txt",
            file=Original(f"Версия: 1\n{source_text}\n{source_text}\n".encode()),
            file_url="https://example.test/I82.txt",
        )
        target = Document(
            source="manual", number="А", reference="standard-a.txt", filename="standard-a.txt",
            file=Original("Стандарт А\nВерсия: 1\nПроверять раз в год.\n".encode()),
        )
        install_vault(self.dsn)
        with patch.object(runtime, "archive", return_value=self.archive), patch.dict(
            os.environ, {"CORPUS_DATABASE_URL": self.dsn}
        ):
            self.archive.collect("source-only", source.reference, lambda: source)
            self.assertEqual(runtime.update_vault("source-only"), 1)
            with psycopg.connect(self.dsn) as conn:
                pending = conn.execute(
                    "SELECT quote_hk, resolved_target_document, relation_kind FROM rv.reference_observations"
                ).fetchall()
                self.assertEqual(len(pending), 2)
                self.assertTrue(all(document is None and kind == "cites" for _, document, kind in pending))
                self.assertEqual(conn.execute("SELECT count(*) FROM rv.document_reference_edges").fetchone()[0], 0)
            self.archive.collect("target-ready", target.reference, lambda: target)
            self.assertEqual(runtime.update_vault("target-ready"), 1)
            self.assertEqual(runtime.update_vault("target-ready"), 0)

        with psycopg.connect(self.dsn) as conn:
            resolved = conn.execute(
                """SELECT r.quote_hk, d.document_code, substr(f.source_text, q.start_char + 1,
                                                             q.end_char - q.start_char)
                   FROM rv.reference_observations r JOIN rv.quote q USING (quote_hk)
                   JOIN rv.fragment f ON f.fragment_hk = q.fragment_hk
                   JOIN rv.h_document d ON d.document_hk = r.resolved_target_document"""
            ).fetchall()
            self.assertEqual({row[0] for row in resolved}, {row[0] for row in pending})
            self.assertTrue(all(code == "А" and quote == "в соответствии со стандартом А"
                                for _, code, quote in resolved))
            self.assertEqual(conn.execute("SELECT count(*) FROM rv.document_reference_edges").fetchone()[0], 1)
            self.assertEqual(
                conn.execute("SELECT DISTINCT source_url FROM rv.reference_observations WHERE artifact_sha = %s",
                             (bytes.fromhex(source.file.digest),)).fetchone()[0],
                source.file_url,
            )

        replacement = Document(
            source=source.source, number=source.number, reference=source.reference, filename=source.filename,
            file=Original("Версия: 1\nПроверять раз в год.\n".encode()), file_url=source.file_url,
        )
        with patch.object(runtime, "archive", return_value=self.archive), patch.dict(
            os.environ, {"CORPUS_DATABASE_URL": self.dsn}
        ):
            self.archive.collect("source-corrected", replacement.reference, lambda: replacement)
            self.assertEqual(runtime.update_vault("source-corrected"), 1)
        with psycopg.connect(self.dsn) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM rv.reference_observations").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT count(*) FROM rv.document_reference_edges").fetchone()[0], 0)
            self.assertEqual(
                conn.execute("SELECT encode(replaced_by_artifact_sha, 'hex') FROM rv.s_edition_artifact_scd2 "
                             "WHERE artifact_sha = %s", (bytes.fromhex(source.file.digest),)).fetchone()[0],
                replacement.file.digest,
            )


class HistoricalScanChecks(IsolatedStorage):
    def test_scans_and_searchable_document_in_the_same_transaction(self):
        pdf = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.write(pdf)
        scan = Original(pdf.getvalue())
        old = Document("manual", "archived.pdf", "archived.pdf", scan, number="Legacy")
        staged = Document("manual", "pending.pdf", "pending.pdf", scan, number="Pending")
        self.ingest.save(old)
        self.archive.stage(Capture(staged, datetime.now(timezone.utc)))
        self.archive.prepare_legacy()
        install_vault(self.dsn)
        good = Document("manual", "text.txt", "text.txt", Original(b"searchable text"), number="T")
        self.archive.collect("next-run", "T", lambda: good)
        with patch.object(runtime, "archive", return_value=self.archive), patch.dict(os.environ, {"CORPUS_DATABASE_URL": self.dsn}):
            self.assertEqual(runtime.update_vault("next-run"), 3)
            self.assertEqual(runtime.update_vault("next-run"), 0)
        with psycopg.connect(self.dsn) as conn:
            statuses = conn.execute("""SELECT doc.document_code, x.status, x.fragment_count, a.s3_key
                FROM rv.h_edition doc JOIN rv.l_edition_artifact l USING(edition_hk)
                JOIN rv.l_capture_artifact a USING(capture_id, artifact_sha, role)
                JOIN corpus.text_extraction x USING(artifact_sha) ORDER BY 1""").fetchall()
        self.assertEqual(statuses, [("Legacy", "no_text", 0, scan.key), ("Pending", "no_text", 0, scan.key),
                                    ("T", "extracted", 1, good.file.key)])
        self.assertEqual(self.archive.read(scan.key, len(scan.data)), scan.data)
        self.assertEqual([row["text"] for row in search_materials(self.dsn)], ["searchable text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
