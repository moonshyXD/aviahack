"""Integration checks with a disposable bucket and database in the local Compose stack."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import boto3
import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from ingestion import manual, runtime
from ingestion.domain import Document, Original
from ingestion.repository import PostgresRegistry
from ingestion.s3 import S3Archive
from ingestion.usecases import Ingest


class IsolatedStorage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        suffix = uuid4().hex
        cls.bucket = f"ingest-check-{suffix}"
        cls.database = f"ingest_check_{suffix}"
        cls.client = boto3.client(
            "s3", endpoint_url="http://s3:9000", region_name="us-east-1",
            aws_access_key_id="corpus-admin", aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
        )
        cls.admin = psycopg.connect("postgresql://registry:local-demo@db/registry", autocommit=True)
        cls.addClassCleanup(cls.admin.close)
        cls.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cls.database)))
        cls.addClassCleanup(cls.admin.execute, sql.SQL("DROP DATABASE {}").format(sql.Identifier(cls.database)))
        cls.dsn = f"postgresql://registry:local-demo@db/{cls.database}"
        with psycopg.connect(cls.dsn) as conn:
            conn.execute((Path(__file__).resolve().parents[2] / "ingestion/schema.sql").read_text())
        cls.client.create_bucket(Bucket=cls.bucket)
        cls.addClassCleanup(cls.remove_test_bucket)
        cls.client.put_bucket_versioning(Bucket=cls.bucket, VersioningConfiguration={"Status": "Enabled"})
        cls.archive = S3Archive(cls.client, cls.bucket)
        cls.ingest = Ingest(cls.archive, PostgresRegistry(cls.dsn))

    @classmethod
    def remove_test_bucket(cls):
        listing = cls.client.list_object_versions(Bucket=cls.bucket)
        for obj in listing.get("Versions", []) + listing.get("DeleteMarkers", []):
            cls.client.delete_object(Bucket=cls.bucket, Key=obj["Key"], VersionId=obj["VersionId"])
        cls.client.delete_bucket(Bucket=cls.bucket)


class StorageChecks(IsolatedStorage):
    def observations(self, reference):
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            return conn.execute(
                "SELECT * FROM corpus.observations WHERE reference=%s", (reference,),
            ).fetchall()

    def versions(self, original):
        rows = self.client.list_object_versions(Bucket=self.bucket, Prefix=original.key)
        return [v for v in rows.get("Versions", []) if v["Key"] == original.key]

    def test_partial_write_concurrent_retry_and_revisions(self):
        document = Document(
            source="test-easa", reference="retained", filename="test.txt", number="1", title="Test",
            file_url="https://example.test/a.txt", file=Original(b"file v1"),
            card_url="https://example.test/a", card=Original(b"<html>card v1</html>"),
        )
        class OfflineRegistry:
            def record(self, observation, received):
                raise ConnectionError("simulated registry outage")

        with self.assertRaises(ConnectionError):
            Ingest(self.archive, OfflineRegistry()).save(document)
        self.assertEqual(self.observations(document.reference), [])
        self.assertEqual(len(self.versions(document.file)), 1)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(self.ingest.save, [document] * 8))
        self.assertEqual(self.ingest.recover_pending(), 1)
        self.assertEqual(list(self.archive.pending()), [])
        self.assertEqual(len(self.observations(document.reference)), 1)
        other_source = replace(document, source="other-publisher", file_url="https://example.test/b.txt")
        self.ingest.save(other_source)
        new_card = replace(document, card=Original(b"<html>card v2</html>"))
        self.ingest.save(new_card)
        new_file = replace(new_card, file=Original(b"file v2"))
        self.ingest.save(new_file)
        rows = self.observations(document.reference)
        self.assertEqual(len(rows), 4)
        self.assertEqual(len({r["file_sha256"] for r in rows}), 2)
        self.assertEqual(len({r["card_sha256"] for r in rows}), 2)
        for original in (document.file, document.card, new_card.card, new_file.file):
            self.assertEqual(len(self.versions(original)), 1)
            fetched = self.client.get_object(Bucket=self.bucket, Key=original.key)
            with fetched["Body"] as body:
                self.assertEqual(body.read(), original.data)

    def test_publisher_changes_before_recovery(self):
        previous = Document(
            source="test-easa", reference="changed-before-retry", filename="directive.txt", number="T",
            file=Original(b"old publisher bytes"), title="Old title", file_url="https://example.test/old",
            card=Original(b"<html>old card</html>"), card_url="https://example.test/card",
        )
        current = replace(
            previous, file=Original(b"replacement bytes"), title="New title", file_url="https://example.test/new",
            card=Original(b"<html>changed publisher card</html>"),
        )
        with patch.object(self.ingest.registry, "record", side_effect=ConnectionError("offline")):
            with self.assertRaises(ConnectionError):
                self.ingest.save(previous)
        pending, = self.archive.pending()
        observed_at = self.archive.load(pending).received_at
        self.ingest.save(current)
        self.assertEqual([r["title"] for r in self.observations(previous.reference)], ["New title"])
        with patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected source refetch")):
            self.assertEqual(self.ingest.recover_pending(), 1)
        rows = {r["title"]: r for r in self.observations(previous.reference)}
        self.assertEqual(set(rows), {"New title", "Old title"})
        old = rows["Old title"]
        self.assertEqual((old["file_url"], old["file_key"], old["card_key"]), (previous.file_url, previous.file.key, previous.card.key))
        self.assertEqual(old["first_received_at"], observed_at)
        self.assertLess(old["first_received_at"], rows["New title"]["first_received_at"])
        self.assertEqual(list(self.archive.pending()), [])

        interrupted = replace(previous, reference="interrupted-upload", file=Original(b"never uploaded before replay"))
        with patch.object(self.archive, "put", side_effect=ConnectionError("upload interrupted")):
            with self.assertRaises(ConnectionError):
                self.ingest.save(interrupted)
        self.assertEqual(self.versions(interrupted.file), [])
        self.assertEqual(self.ingest.recover_pending(), 1)
        self.assertEqual(self.observations(interrupted.reference)[0]["file_sha256"], interrupted.file.digest)
        self.assertEqual(len(self.versions(interrupted.file)), 1)

    def test_local_import_empty_mixed_input_and_provenance(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(manual.filenames(root), [])
            good = root / "manual.txt"
            good.write_bytes(b"manual test")
            original_mtime = good.stat().st_mtime_ns
            metadata = {
                "number": "test-25", "title": "Synthetic document", "source_url": "https://example.test/test-25",
                "downloaded_at": "2026-01-01T10:00:00+03:00",
            }
            (root / "manual.txt.json").write_text(json.dumps(metadata))
            (root / "unlabelled.txt").write_bytes(b"without publisher metadata")
            (root / "damaged.pdf").write_bytes(b"<html>not a PDF</html>")
            (root / "unfinished.part").write_bytes(b"partial")
            (root / "link.pdf").symlink_to(good)
            failed = set()
            with (
                patch.dict(os.environ, {"CORPUS_MANUAL_DIR": directory}),
                patch.object(runtime, "ingestion", return_value=self.ingest),
                patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected publisher HTTP")),
            ):
                for name in manual.filenames(root):
                    try:
                        runtime.save_manual(name)
                    except (ValueError, OSError):
                        failed.add(name)
            self.assertEqual(failed, {"damaged.pdf", "link.pdf"})
            self.assertEqual((good.read_bytes(), good.stat().st_mtime_ns), (b"manual test", original_mtime))
            row, = self.observations("manual.txt")
            self.assertEqual(row["file_url"], metadata["source_url"])
            self.assertEqual(row["title"], metadata["title"])
            self.assertEqual(row["number"], metadata["number"])
            self.assertEqual(row["downloaded_at"].isoformat(), "2026-01-01T07:00:00+00:00")
            blank, = self.observations("unlabelled.txt")
            for field in ("number", "title", "file_url", "card_url", "downloaded_at"):
                self.assertIsNone(blank[field])
            self.assertEqual(self.observations("damaged.pdf"), [])
            with self.client.get_object(Bucket=self.bucket, Key=row["file_key"])["Body"] as body:
                self.assertEqual(body.read(), good.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
