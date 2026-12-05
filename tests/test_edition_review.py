import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.__main__ import snapshot
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer, alerts
from service.analyze_worker import load_run, save_run


class EditionReviewTests(unittest.TestCase):
    examples = Path(__file__).resolve().parents[1] / "agent/examples/edition-review"

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.files = Path(directory.name) / "files"
        shutil.copytree(self.examples, self.files)
        self.engine = Analyzer(read_knowledge(Path("docs/agent")), GrammarExtractor(), ScopeSearch)

    def analyze(self, date="2026-07-01", previous=None):
        return self.engine.analyze(snapshot(self.files, date), previous)

    def test_unknown_execution_and_specific_exception_are_distinct(self):
        for phrase in ("не указано", "неизвестно", "нет данных", "н/д"):
            with self.subTest(phrase=phrase):
                file = self.files / "I214.txt"
                file.write_text((self.examples / file.name).read_text().replace("не указано", phrase))
                cards = {c.case_id: c for c in self.analyze().findings()}
                self.assertEqual(cards["I213/3.3"].rule_id, "explicit_exception")
                card = cards["I214/4.1"]
                self.assertEqual(card.verdict, "needs_expert")
                self.assertIsNone(card.recommended_months)
                self.assertIn("исполнение", card.expert_review.question)
                self.assertEqual({e.doc_id for e in card.evidence}, {"P212", "R211", "I214"})

    def test_stale_reference_and_original_clauses_survive_cached_and_incremental_runs(self):
        old = self.analyze("2026-06-30")
        july = self.analyze(previous=old)
        self.assertEqual(self.analyze().findings(), july.findings())
        self.assertEqual({a.case_id for a in alerts(old, july)}, {"I213/3.1", "I214/4.2"})
        finding = next(c for c in july.findings() if c.case_id == "I214/4.2")
        self.assertEqual((finding.verdict, finding.rule_id, finding.recommended_months),
                         ("conflict", "obsolete_reference", 13))
        terms = {e.role: e for e in finding.evidence}
        for role, filename, section, text in (
            ("previous_requirement", "R211-v1.txt", "1.1", "11 месяцев"),
            ("general_requirement", "R211-v2.txt", "1.1", "13 месяцев"),
            ("effective_date", "R211-v2.txt", "@edition", "2026-07-01"),
        ):
            ev = terms[role]
            self.assertEqual((ev.source_file, ev.section_id), (filename, section))
            self.assertIn(text, ev.quote)
            self.assertIn(ev.quote, (self.files / filename).read_text())
        state = self.files.parent / "cache.json"
        save_run(july, state)
        warm = self.analyze(previous=load_run(state))
        self.assertEqual(warm.findings(), july.findings())
        self.assertEqual((warm.work.checked, warm.work.reused_findings), (0, 5))
        self.assertFalse(alerts(july, warm))
        archive = self.files / "R211-v1.txt"
        archive.write_text(archive.read_text().replace("11 месяцев", "10 месяцев"))
        corrected = self.analyze(previous=warm)
        self.assertEqual(corrected.findings(), self.analyze().findings())
        self.assertEqual(corrected.work.checked, 1)
        ev = next(e for f in corrected.findings() for e in f.evidence if e.role == "previous_requirement")
        self.assertIn("10 месяцев", ev.quote)
