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


class PipelineChecks(IsolatedStorage):
    def test_delivery_and_publication(self):
        original = Document(source="manual", number="T", reference="T.txt", filename="T.txt",
                            title="A", file=Original(b"Version 1\nOriginal text A"))
        changed = Document(source="manual", number="T", reference="T.txt", filename="T.txt",
                           title="B", file=Original(b"Version 1\nChanged text B"))
        root = Path(__file__).resolve().parents[2]
        with psycopg.connect(self.dsn) as conn:
            conn.execute((root / "service/design/data_vault.sql").read_text())
            conn.execute((root / "ingestion/vault_delivery.sql").read_text())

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
        root = Path(__file__).resolve().parents[2]
        with psycopg.connect(self.dsn) as conn:
            conn.execute((root / "service/design/data_vault.sql").read_text())
            conn.execute((root / "ingestion/vault_delivery.sql").read_text())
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
