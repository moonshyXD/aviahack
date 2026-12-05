import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent.adapters import GrammarExtractor, LocalSnapshot, ScopeSearch, read_knowledge
from agent.usecases import Analyzer, alerts

ROOT = Path(__file__).resolve().parents[2]
DATE = "2032-02-29"


def section(doc, key, text, version="1"):
    return dict(doc_id=doc, version=version, section_id=key, text=text)


def corpus(appendix, version="1"):
    rows = [
        section("R", "r-x", "Объект X. Интервал контроля: 12 месяцев. Исключения: приложение P."),
        section("R", "r-y", "Объект Y. Интервал контроля: 24 месяца. Исключения: приложение P."),
        section("Другой", "ложный", "Объект X. Для исполнения Б интервал контроля: 99 месяцев."),
    ]
    for key, obj, variant, interval in (
        ("xa", "X", "А", "12 месяцев"), ("xb", "X", "Б", "18 месяцев"),
        ("ya", "Y", "А", "24 месяца"), ("yb", "Y", "Б", "18 месяцев"),
    ):
        rows.append(section("I", key, f"Объект {obj}. Исполнение {variant}. Интервал контроля: "
                                      f"{interval}. Основание: регламент R."))
    rows.extend(section("P", key, text, version) for key, text in appendix)
    return dict(analysis_date=DATE, created_for_testing=True, sections=rows)


UNRELATED = ("anchor", "Объект Z. Исключение не распространяется на исполнение Б.")
EXCEPTION = ("p", "Объект X. Для исполнения Б интервал контроля: 18 месяцев.")
DENIAL = ("p", "Объект X. Исключение не распространяется на исполнение Б.")

GENERAL = "general_interval"
EXPLICIT = "explicit_exception"
MISSING = "missing_evidence"

BASELINE = {
    "xa": ("compatible", GENERAL, None, ()),
    "xb": ("conflict", GENERAL, 12, ()),
    "ya": ("compatible", GENERAL, None, ()),
    "yb": ("conflict", GENERAL, 24, ()),
}
XB_EXCEPTION = ("compatible", EXPLICIT, None, ("p",))
XB_DENIAL = ("conflict", GENERAL, 12, ("p",))
STATES = {
    "base": ((UNRELATED,), BASELINE),
    "positive": ((UNRELATED, EXCEPTION), {**BASELINE, "xb": XB_EXCEPTION}),
    "denied": ((UNRELATED, DENIAL), {**BASELINE, "xb": XB_DENIAL}),
    "other variant": (
        (UNRELATED, ("p", "Объект X. Для исполнения А интервал контроля: 18 месяцев.")),
        {**BASELINE, "xa": ("conflict", EXPLICIT, 18, ("p",))},
    ),
    "other object": (
        (UNRELATED, ("p", "Объект Y. Для исполнения Б интервал контроля: 18 месяцев.")),
        {**BASELINE, "yb": ("compatible", EXPLICIT, None, ("p",))},
    ),
    "polarity clash": (
        (UNRELATED, EXCEPTION, ("q", DENIAL[1])),
        {**BASELINE, "xb": ("needs_expert", MISSING, None, ("p", "q"))},
    ),
    "value clash": (
        (UNRELATED, EXCEPTION, ("q", "Объект X. Для исполнения Б интервал контроля: 36 месяцев.")),
        {**BASELINE, "xb": ("needs_expert", MISSING, None, ("p", "q"))},
    ),
    "corroborated": (
        (UNRELATED, EXCEPTION, ("q", EXCEPTION[1])),
        {**BASELINE, "xb": ("compatible", EXPLICIT, None, ("p", "q"))},
    ),
    "moved": (
        (UNRELATED, ("p-new", EXCEPTION[1])),
        {**BASELINE, "xb": ("compatible", EXPLICIT, None, ("p-new",))},
    ),
    "missing appendix": ((), {key: ("needs_expert", MISSING, None, ()) for key in BASELINE}),
}


class CoreScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analyzer = Analyzer(read_knowledge(ROOT / "docs" / "agent"), GrammarExtractor(), ScopeSearch)

    def assert_decisions(self, run, snapshot, oracle):
        findings = {f.case_id: f for f in run.findings()}
        self.assertCountEqual([f.case_id for f in run.findings()], oracle)
        rows = {(r["doc_id"], r["section_id"]): r for r in snapshot["sections"]}
        for case, (verdict, rule, months, appendix_ids) in oracle.items():
            with self.subTest(case=case):
                finding = findings[case]
                self.assertEqual((finding.verdict, finding.rule_id, finding.recommended_months),
                                 (verdict, rule, months))
                regulation = {"xa": "r-x", "xb": "r-x", "ya": "r-y", "yb": "r-y"}[case]
                sources = [("I", case, "target_instruction"), ("R", regulation, "general_requirement")]
                sources.extend(("P", key, "exception") for key in appendix_ids)
                expected = [(doc, key, rows[doc, key]["version"], rows[doc, key]["text"], role)
                            for doc, key, role in sources]
                self.assertCountEqual([(e.doc_id, e.section_id, e.version, e.quote, e.role)
                                       for e in finding.evidence], expected)

    def test_scoped_revisions_against_decision_table(self):
        changed = "decision_changed"
        transitions = (
            ("base", "positive", [("xb", changed)]),
            ("positive", "base", [("xb", changed)]),
            ("positive", "other variant", [("xa", changed), ("xb", changed)]),
            ("positive", "other object", [("xb", changed), ("yb", changed)]),
            ("positive", "denied", [("xb", changed)]),
            ("denied", "positive", [("xb", changed)]),
            ("denied", "base", [("xb", "evidence_lost")]),
            ("base", "denied", []),
            ("positive", "polarity clash", [("xb", changed)]),
            ("positive", "value clash", [("xb", changed)]),
            ("positive", "corroborated", []),
            ("positive", "moved", []),
            ("positive", "positive", []),
            ("base", "missing appendix", [(case, changed) for case in BASELINE]),
            ("missing appendix", "base", [(case, changed) for case in BASELINE]),
        )
        for before, after, expected_alerts in transitions:
            with self.subTest(before=before, after=after):
                prior_rows, prior_oracle = STATES[before]
                next_rows, next_oracle = STATES[after]
                old = corpus(prior_rows)
                new = corpus(next_rows, version="2")
                previous = self.analyzer.analyze(LocalSnapshot(old))
                self.assert_decisions(previous, old, prior_oracle)
                full = self.analyzer.analyze(LocalSnapshot(new))
                incremental = self.analyzer.analyze(LocalSnapshot(new), previous)
                self.assert_decisions(full, new, next_oracle)
                self.assertEqual(incremental.findings(), full.findings())
                changes = alerts(previous, incremental)
                self.assertEqual(changes, alerts(previous, full))
                self.assertCountEqual([(a.case_id, a.reason) for a in changes], expected_alerts)
                before_by_id = {f.case_id: f for f in previous.findings()}
                after_by_id = {f.case_id: f for f in full.findings()}
                for alert in changes:
                    self.assertEqual(alert.before, before_by_id[alert.case_id])
                    self.assertEqual(alert.after, after_by_id[alert.case_id])
                if before == "base" and after == "positive":
                    self.assertEqual(incremental.work.checked, 1)
                    self.assertEqual(incremental.work.reused_findings, 3)

    def test_general_revisions_cross_the_exact_month_boundary(self):
        old = corpus((UNRELATED,))
        previous = self.analyzer.analyze(LocalSnapshot(old))
        for months, xa, xb in (
            (11, ("conflict", GENERAL, 11, ()), ("conflict", GENERAL, 11, ())),
            (13, ("conflict", GENERAL, 13, ()), ("conflict", GENERAL, 13, ())),
            (18, ("conflict", GENERAL, 18, ()), ("compatible", GENERAL, None, ())),
        ):
            with self.subTest(months=months):
                new = corpus((UNRELATED,))
                for row in new["sections"]:
                    if row["doc_id"] == "R":
                        row["version"] = "2"
                    if row["section_id"] == "r-x":
                        row["text"] = row["text"].replace("12 месяцев", f"{months} месяцев")
                full = self.analyzer.analyze(LocalSnapshot(new))
                incremental = self.analyzer.analyze(LocalSnapshot(new), previous)
                self.assert_decisions(full, new, {**BASELINE, "xa": xa, "xb": xb})
                self.assertEqual(incremental.findings(), full.findings())
                changes = alerts(previous, incremental)
                self.assertEqual(changes, alerts(previous, full))
                self.assertCountEqual([(a.case_id, a.reason) for a in changes],
                                      [("xa", "decision_changed"), ("xb", "decision_changed")])
                self.assertEqual(incremental.work.checked, 2)

    def test_relocating_an_unresolved_clause_updates_its_address_without_an_alert(self):
        def unresolved(key, version):
            return corpus((UNRELATED, (key, "Условие требует уточнения.")), version)

        previous = self.analyzer.analyze(LocalSnapshot(unresolved("old-address", "1")))
        new = LocalSnapshot(unresolved("new-address", "2"))
        full = self.analyzer.analyze(new)
        incremental = self.analyzer.analyze(new, previous)
        self.assertEqual(incremental.findings(), full.findings())
        for run, key in ((previous, "old-address"), (incremental, "new-address")):
            self.assertCountEqual([f.case_id for f in run.findings()], BASELINE)
            for finding in run.findings():
                self.assertEqual(finding.verdict, "needs_expert")
                self.assertIn(key, finding.reason)
        self.assertEqual([a.case_id for a in alerts(previous, incremental)], [])
        self.assertEqual(alerts(previous, full), ())

    def test_instruction_addition_and_removal(self):
        new = corpus((UNRELATED,))
        old = dict(new, sections=[row for row in new["sections"] if row["section_id"] not in {"xa", "xb"}])
        for before, after, expected in (
            (old, new, [("xb", "new_finding")]),
            (new, old, [("xa", "instruction_removed"), ("xb", "instruction_removed")]),
        ):
            with self.subTest(expected=expected):
                previous = self.analyzer.analyze(LocalSnapshot(before))
                full = self.analyzer.analyze(LocalSnapshot(after))
                incremental = self.analyzer.analyze(LocalSnapshot(after), previous)
                ids = {row["section_id"] for row in after["sections"] if row["doc_id"] == "I"}
                self.assert_decisions(full, after, {key: BASELINE[key] for key in ids})
                self.assertEqual(full.findings(), incremental.findings())
                changes = alerts(previous, incremental)
                self.assertEqual(changes, alerts(previous, full))
                self.assertCountEqual([(a.case_id, a.reason) for a in changes], expected)
                for alert in changes:
                    self.assertEqual(alert.before is None, alert.reason == "new_finding")
                    self.assertEqual(alert.after is None, alert.reason == "instruction_removed")

    def test_cli_bytes_are_stable_across_order_and_hash_seed(self):
        baseline = None
        with tempfile.TemporaryDirectory() as work:
            old_path, new_path = (Path(work) / name for name in ("before.json", "after.json"))
            for order_seed, hash_seed in ((0, 1), (0, 101), (37, 1), (59, 101)):
                with self.subTest(order_seed=order_seed, hash_seed=hash_seed):
                    rng = random.Random(order_seed)
                    for path, state, version in ((old_path, "positive", "1"), (new_path, "other object", "2")):
                        data = corpus(STATES[state][0], version)
                        rng.shuffle(data["sections"])
                        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-B", "-m", "agent", "revisions", old_path, new_path, "--verify-full"],
                        cwd=ROOT, capture_output=True, env={**os.environ, "PYTHONHASHSEED": str(hash_seed)},
                        timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertTrue(payload["equivalent"])
                    self.assertEqual(payload["context"]["analysis_date"], DATE)
                    self.assertCountEqual([a["case_id"] for a in payload["alerts"]], ["xb", "yb"])
                    if baseline is None:
                        baseline = result.stdout
                    self.assertEqual(result.stdout, baseline)

    def test_ambiguous_snapshot_identifiers_raise_value_error(self):
        snapshot = corpus((UNRELATED,))
        instruction = next(row for row in snapshot["sections"] if row["section_id"] == "xb")
        for extra in (instruction, dict(instruction, doc_id="J"), dict(instruction, section_id="xc", version="2")):
            with self.subTest(extra=extra):
                invalid = dict(snapshot, sections=[*snapshot["sections"], extra])
                with self.assertRaises(ValueError):
                    self.analyzer.analyze(LocalSnapshot(invalid))
