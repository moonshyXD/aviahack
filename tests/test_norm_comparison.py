import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.__main__ import coverage, snapshot
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer, alerts
from service.analyze_worker import load_run, save_run


class NormComparisonTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.engine = Analyzer(read_knowledge(Path("docs/agent")), GrammarExtractor(), ScopeSearch)

    def doc(self, name, months, obj="X", variant=""):
        scope = f"Исполнение: {variant}\n" if variant else ""
        (self.folder / f"{name}.txt").write_text(
            f"Регламент {name}\ncreated_for_testing: true\n{scope}1. Объект {obj}. Интервал контроля: {months} месяцев.\n",
            encoding="utf-8")

    def analyze(self, previous=None):
        return self.engine.analyze(snapshot(self.folder, "2026-10-19"), previous)

    def test_conflict_requires_an_expert_and_both_verbatim_sources(self):
        examples = Path(__file__).resolve().parents[1] / "agent/examples/two-regulations"
        for path in sorted(examples.glob("*.txt"), reverse=True):
            (self.folder / path.name).write_bytes(path.read_bytes())
        run = self.analyze()
        finding, = run.findings()
        self.assertEqual(finding.verdict, "conflict")
        self.assertTrue(finding.expert_review.required)
        self.assertIsNone(finding.recommended_months)
        self.assertIsNone(coverage(run)["empty_reason"])
        self.assertEqual([(e.source_file, e.section_id) for e in finding.evidence], [("R71.txt", "1"), ("R72.txt", "1")])
        for e in finding.evidence:
            self.assertIn(e.quote, (self.folder / e.source_file).read_text(encoding="utf-8"))
        self.assertEqual(run.results()[0].watched_docs, {"R71", "R72"})

    def test_separate_scope_and_incremental_revision(self):
        self.doc("R71", 12)
        self.doc("R72", 24)
        self.doc("R73", 30, "Y")
        self.doc("R74", 30, "Y")
        old = self.analyze()
        state = self.folder / "state.json"
        save_run(old, state)
        old = load_run(state)
        self.doc("R72", 12)
        current = self.analyze(old)
        self.assertEqual(current.findings(), self.analyze().findings())
        self.assertEqual(current.work.reused_findings, 1)
        event, = alerts(old, current)
        self.assertEqual((event.before.verdict, event.after.verdict), ("conflict", "compatible"))
        self.assertEqual(event.before.case_id, event.after.case_id)
        self.assertEqual(alerts(current, self.analyze(current)), ())

    def test_disjoint_variants_do_not_generate_a_conflict(self):
        self.doc("R71", 12, variant="А")
        self.doc("R72", 24, variant="Б")
        self.assertFalse(self.analyze().findings())

    def test_bounds_and_priority_with_an_unrelated_instruction(self):
        def write(name, title, text):
            (self.folder / (name + ".txt")).write_text(
                f"{title} {name}\ncreated_for_testing: true\nОбъект: узел X\n1. {text}\n", encoding="utf-8")

        write("R71", "Регламент", "Масса не более 3 кг.")
        write("S72", "Стандарт", "Масса не менее 3000 г.")
        write("I73", "Инструкция", "Объект Y. Исполнение Б. Интервал контроля: 24 месяца. Основание: регламент R99.")
        before = self.analyze()
        peer, = [f for f in before.findings() if f.rule_id == "norm_limits"]
        self.assertEqual(peer.verdict, "compatible")
        write("S72", "Стандарт", "Масса более 3000 г.")
        after = self.analyze(before)
        changed, = alerts(before, after)
        self.assertEqual((changed.after.verdict, changed.after.type), ("conflict", "units"))
        self.assertIn("S72", changed.after.proposal)
        self.assertEqual(changed.after.case_id, peer.case_id)

    def test_multiple_regulations_create_one_case_and_removal_emits_one_alert(self):
        for name, value in (("R71", 12), ("R72", 24), ("R73", 24)):
            self.doc(name, value)
        old = self.analyze()
        finding, = old.findings()
        self.assertEqual(len(finding.evidence), 3)
        (self.folder / "R72.txt").unlink()
        (self.folder / "R73.txt").unlink()
        new = self.analyze(old)
        change, = alerts(old, new)
        self.assertEqual(change.reason, "norm_comparison_removed")
        self.assertEqual(change.before.case_id, finding.case_id)
        self.assertIsNone(change.after)
