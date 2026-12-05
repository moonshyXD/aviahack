import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from agent.__main__ import snapshot
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer, alerts
from service.analyze_worker import load_run, save_run
from service.decisions import review_case


class PeerInstructionsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.agent = Analyzer(read_knowledge(Path("docs/agent")), GrammarExtractor(), ScopeSearch)

    def put(self, doc, value, *, label="Масса упаковки на отправление", parent="", role="Инструкция"):
        intro = f"## {parent}\n\n" if parent else ""
        (self.root / (doc + ".md")).write_text(
            f"# {role} {doc}\n\n{intro}### 2. {label}\n\n{label} — {value}.\n", encoding="utf-8")

    def analyze(self, old=None):
        return self.agent.analyze(snapshot(self.root, "2026-12-05"), old)

    def test_numeric_disagreement_is_proven_but_authority_is_open(self):
        self.put("I41", "10 кг")
        self.put("I42", "15 кг")
        f, = self.analyze().findings()
        self.assertEqual(f.verdict, "conflict")
        self.assertEqual(f.rule_id, "peer_instructions")
        self.assertEqual({e.source_file for e in f.evidence}, {"I41.md", "I42.md"})
        self.assertTrue(f.expert_review.required)
        self.assertEqual(f.expert_review.reason_code, "uncertain_authority")
        self.assertEqual(f.priority_documents, ())
        self.assertIsNone(f.proposal)
        self.assertEqual(review_case(asdict(f))["actions"], ["referred"])

    def test_different_scopes_and_units_do_not_prove_disagreement(self):
        self.put("I41", "10 кг", parent="Для склада А")
        self.put("I42", "15 кг", parent="Для склада Б")
        self.assertFalse(any(f.verdict == "conflict" for f in self.analyze().findings()))
        self.put("I42", "15 см", parent="Для склада А")
        self.assertFalse(any(f.verdict == "conflict" for f in self.analyze().findings()))

    def test_same_directionless_limit_can_be_equivalent_after_unit_conversion(self):
        label = "Предельная масса упаковки"
        self.put("R41", "12 кг", label=label, role="Стандарт")
        self.put("I42", "12000 г", label=label)
        f, = self.analyze().findings()
        self.assertEqual(f.verdict, "compatible")
        self.assertFalse(f.expert_review.required)
        self.assertEqual(len(f.evidence), 2)
        self.put("I42", "11 кг", label=label)
        f, = self.analyze().findings()
        self.assertEqual(f.verdict, "needs_expert")
        self.assertIn("границ", f.reason)
        self.assertEqual(len(f.evidence), 2)

    def test_regulation_and_removal_match_cold_replay(self):
        self.put("I41", "12 кг")
        self.put("I42", "15 кг")
        old = self.analyze()
        state = self.root / "prior.json"
        save_run(old, state)
        self.put("R43", "12 кг", role="Стандарт")
        revised = self.analyze(load_run(state))
        self.assertEqual(revised.findings(), self.analyze().findings())
        self.assertEqual({f.verdict for f in revised.findings()}, {"compatible", "conflict"})
        (self.root / "R43.md").unlink()
        (self.root / "I41.md").unlink()
        last = self.analyze(revised)
        self.assertEqual(last.findings(), self.analyze().findings())
        single, = last.findings()
        self.assertEqual(single.verdict, "needs_expert")

    def test_explicit_missing_regulation_remains_visible(self):
        for doc, mass in (("I41", 10), ("I42", 15)):
            (self.root / (doc + ".txt")).write_text(
                f"Инструкция {doc}\nОбъект: конверт\nОснование: регламент R99\n1. Масса {mass} кг.\n")
        findings = self.analyze().findings()
        self.assertEqual(len(findings), 2)
        self.assertTrue(all(f.verdict == "needs_expert" and "R99" in f.reason for f in findings))

    def test_three_instructions_do_not_make_equal_values_into_a_conflict(self):
        for doc, value in (("I41", "10 кг"), ("I42", "10000 г"), ("I43", "15 кг")):
            self.put(doc, value)
        conflict = [f for f in self.analyze().findings() if f.verdict == "conflict"]
        self.assertTrue(conflict)
        for f in conflict:
            self.assertFalse(f.proposal or f.priority_documents)
            first = f.evidence[0]
            self.assertTrue(f.basis_indices)
            for i in f.basis_indices:
                self.assertIn("I43.md", (first.source_file, f.evidence[i].source_file))
        self.assertEqual({e.source_file for f in conflict for e in f.evidence}, {"I41.md", "I42.md", "I43.md"})

    def test_two_compatible_minima_do_not_certify_regulatory_compliance(self):
        self.put("I41", "12 мм", label="Минимальная толщина обшивки")
        self.put("I42", "15 мм", label="Минимальная толщина обшивки")
        findings = self.analyze().findings()
        self.assertFalse(any(f.verdict == "conflict" for f in findings))
        self.assertTrue(any(f.expert_review.required for f in findings))

    def test_only_disjoint_participants_replace_generic_gaps(self):
        for doc, value in (("I43", "не более 20 кг"), ("I42", "20 кг"), ("I41", "10 кг")):
            self.put(doc, value)
        original = self.analyze()
        peer, = [f for f in original.findings() if f.rule_id == "peer_instructions"]
        single, = [f for f in original.findings() if f.rule_id == "missing_evidence"]
        self.assertEqual({e.source_file for e in peer.evidence}, {"I41.md", "I42.md"})
        self.assertEqual(single.evidence[0].source_file, "I43.md")
        state = self.root / "prior.json"
        save_run(original, state)
        self.assertEqual(original.findings(), load_run(state).findings())
        self.put("R44", "не более 15 кг", role="Стандарт")
        newer = self.analyze(load_run(state))
        self.assertEqual(newer.findings(), self.analyze().findings())
        official = {f.evidence[0].source_file: f.verdict for f in newer.findings()}
        self.assertEqual((official["I41.md"], official["I42.md"]), ("compatible", "conflict"))
        (self.root / "R44.md").unlink()
        self.assertEqual(self.analyze(newer).findings(), original.findings())

    def test_multiple_ambiguous_standards_keep_all_addresses(self):
        for name, value in (("R41", "3 мм"), ("R42", "3 мм"), ("I43", "5 мм")):
            self.put(name, value, label="Предельная глубина выемки", role="Стандарт" if name.startswith("R") else "Инструкция")
        f, = self.analyze().findings()
        self.assertEqual(f.verdict, "needs_expert")
        self.assertEqual({e.source_file for e in f.evidence}, {"R41.md", "R42.md", "I43.md"})

    def test_peer_comparison_preserves_each_inherited_scope_quote(self):
        for name, mass in (("I41", 10), ("I42", 12)):
            self.put(name, f"{mass} кг", parent="Для склада А")
        f, = self.analyze().findings()
        self.assertEqual(f.verdict, "conflict")
        for file in ("I41.md", "I42.md"):
            self.assertTrue(any(e.source_file == file and e.quote == "## Для склада А" for e in f.evidence))

    def test_public_export_keeps_only_actual_pairs(self):
        from service.report_view import ReportView
        for name, value in (("I41", "10 кг"), ("I42", "10000 г"), ("I43", "15 кг")):
            self.put(name, value)
        f, = self.analyze().findings()
        view = ReportView({"report": {"findings": [asdict(f)]}})
        rows = list(view.rows(asdict(f)))
        self.assertEqual({(r["doc_a"], r["doc_b"]) for r in rows}, {("I41","I43"), ("I42","I43")})
        self.assertTrue(all("приоритет" in r["unification"] for r in rows))

    def test_scopes_declared_in_the_document_titles_are_not_equivalent(self):
        for name, scope, value in (("I41", "для склада А", 12), ("I42", "для склада Б", 15)):
            self.put(name, f"{value} кг")
            path = self.root / (name + ".md")
            path.write_text(path.read_text().replace(f"# Инструкция {name}", f"# Инструкция {name} {scope}"))
        self.assertFalse(any(f.verdict == "conflict" for f in self.analyze().findings()))


    def test_grouping_keeps_existing_instruction_out_of_removal_alerts(self):
        self.put("I41", "10 кг")
        old = self.analyze()
        self.put("I42", "15 кг")
        new = self.analyze(old)
        self.assertEqual([a.reason for a in alerts(old, new)], ["new_finding"])

    def test_title_scope_covers_flat_paragraph_and_named_period(self):
        for heading, body in (("для склада", "Масса упаковки на отправление — {} кг."),
                              ("в период", "## 2. Масса упаковки на отправление\n\nМасса упаковки на отправление — {} кг.")):
            for name, suffix, value in (("I41", "погрузки", 10), ("I42", "разгрузки", 20)):
                (self.root / (name + ".md")).write_text(f"# Инструкция {name} {heading} {suffix}\n\n"+body.format(value))
            self.assertFalse(any(f.verdict == "conflict" for f in self.analyze().findings()), heading)

    def test_three_instructions_with_ambiguous_limit_share_one_direction_question(self):
        for name, value in (("I41", "5 кг"), ("I42", "3 кг"), ("I43", "3000 г")):
            self.put(name, value, label="Предельная масса контрольного груза")
        f, = self.analyze().findings()
        self.assertEqual((f.rule_id, f.verdict), ("peer_bound", "needs_expert"))
        self.assertIn("граница", f.expert_review.question)
        self.assertEqual(len(f.evidence), 3)
        self.assertEqual(f.comparison_pairs, ((0, 1), (0, 2)))
        self.assertFalse(f.proposal or f.priority_documents)
        self.put("I41", "3 кг", label="Предельная масса контрольного груза")
        equal, = self.analyze().findings()
        self.assertEqual(equal.verdict, "compatible")
        self.assertTrue(equal.expert_review.required)
