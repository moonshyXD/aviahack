from contextlib import nullcontext
from datetime import date
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, create_autospec, patch
from uuid import uuid4

from service.agent_cli import LocalAgent
from service.domain import IndexUnavailable, Source, Submission
from service.usecases import Corpus, Demo, Registry, SearchIndex


ROOT = Path(__file__).resolve().parents[1]


class UserDatasetScopeTests(unittest.TestCase):
    @patch.dict(os.environ, {"DEEPSEEK_API_KEY": "scope-fixture", "DEEPSEEK_BASE_URL": "http://127.0.0.1:9/v1"})
    def test_create_analyzes_only_uploaded_regulations(self):
        fixtures = ROOT / "agent/examples/two-regulations"
        originals = {name: (fixtures / name).read_bytes() for name in ("R71.txt", "R72.txt")}
        day = date(2026, 10, 19)
        uploads = tuple(Source(name, data) for name, data in originals.items())
        for scope in ({"include_corpus": False}, {}):
            with self.subTest(scope=scope):
                submission = Submission(uuid4(), day, uploads, name="Два регламента", **scope)
                corpus = create_autospec(Corpus, instance=True, spec_set=True)
                registry = create_autospec(Registry, instance=True, spec_set=True)
                registry.operation.return_value = None
                slot = Mock()
                slot.current.return_value = None
                registry.snapshot_lock.return_value = nullcontext(slot)
                run_id = uuid4()
                registry.publish.return_value = {"run_id": run_id, "created": True}
                registry.run.return_value = {"report": {}}
                registry.index_job.return_value = nullcontext(([], Mock(return_value={"run_id": run_id})))
                index = create_autospec(SearchIndex, instance=True)
                index.endpoint = "http://127.0.0.1:9"
                index.write.side_effect = IndexUnavailable("Индекс отключён в тесте изоляции корпуса.")
                demo = Demo(registry, LocalAgent(ROOT), index, corpus)

                with patch("service.hybrid.encoder", side_effect=RuntimeError("test offline encoder")):
                    _, created = demo.submit(submission)

                corpus.publication.assert_not_called()
                corpus.originals.assert_not_called()
                corpus.read_original.assert_not_called()
                self.assertTrue(created)
                registry.publish.assert_called_once()
                _, _, files, analysis = registry.publish.call_args.args
                self.assertCountEqual(files, uploads)
                index.write.assert_called_once()
                report = analysis.report
                self.assertEqual(report["retrieval"]["collections"], ["upload"])
                self.assertEqual(report["analysis_mode"], "deepseek")
                self.assertEqual(report["context"]["analysis_date"], day.isoformat())
                self.assertCountEqual([doc["source_file"] for doc in report["documents"]], originals)
                finding, = report["findings"]
                self.assertEqual(finding["verdict"], "conflict")
                self.assertCountEqual([(e["doc_id"], e["source_file"], e["section_id"]) for e in finding["evidence"]],
                                      [("R71", "R71.txt", "1"), ("R72", "R72.txt", "1")])
                intervals = {"R71.txt": "12 месяцев", "R72.txt": "24 месяца"}
                for evidence in finding["evidence"]:
                    name = evidence["source_file"]
                    self.assertIn(intervals[name], evidence["quote"])
                    self.assertIn(evidence["quote"], originals[name].decode("utf-8"))
