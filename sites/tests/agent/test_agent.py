import copy
import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from agent.adapters import GrammarExtractor, LocalSnapshot, ScopeSearch, read_knowledge
from agent.domain import Address
from agent.usecases import Analyzer, alerts, revise

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "agent" / "examples"
DOCS = ROOT / "docs" / "agent"


def example(name):
    return json.loads((EXAMPLES / (name + ".json")).read_text(encoding="utf-8"))


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "agent", *args], cwd=ROOT, capture_output=True,
        text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.knowledge = read_knowledge(DOCS)
        self.analyzer = Analyzer(self.knowledge, GrammarExtractor(), ScopeSearch)
        self.data = example("after")

    def cases(self):
        return {f.case_id: f for f in self.analyzer.analyze(LocalSnapshot(self.data)).findings()}

    def test_default_and_explicit_analysis_date(self):
        del self.data["analysis_date"]
        self.assertEqual(LocalSnapshot(self.data).analysis_date, date.today().isoformat())
        self.data["analysis_date"] = "2024-08-15"
        self.assertEqual(LocalSnapshot(self.data).analysis_date, "2024-08-15")

    def test_decisions_quotes_and_reads(self):
        run = self.analyzer.analyze(LocalSnapshot(self.data))
        findings = {f.case_id: f for f in run.findings()}
        self.assertEqual(len(findings), 5)
        exception = findings["i.2"]
        self.assertEqual((exception.verdict, exception.rule_id, exception.recommended_months),
                         ("conflict", "explicit_exception", 18))
        self.assertEqual([e.role for e in exception.evidence],
                         ["target_instruction", "general_requirement", "exception"])
        by_id = {(r["doc_id"], r["version"], r["section_id"]): r["text"] for r in self.data["sections"]}
        reads = {(r.doc_id, r.version, r.section_id) for r in run.trace if r.tool == "verify_quote"}
        for finding in findings.values():
            for e in finding.evidence:
                address = (e.doc_id, e.version, e.section_id)
                self.assertIn(address, reads)
                self.assertEqual(e.quote, by_id[address])
        self.assertEqual(findings["i.1"].verdict, "compatible")
        self.assertIn("не распространяется", findings["i.1"].evidence[-1].quote)
        self.assertEqual(findings["i.4"].recommended_months, 12)
        self.assertIn("R-2", findings["i.5"].reason)
        self.assertEqual(findings["i.5"].rule_id, "missing_evidence")

    def test_explicit_links_survive_empty_search_and_wrong_rank(self):
        class EmptySearch:
            def search(self, instruction):
                return ()

        self.analyzer = Analyzer(self.knowledge, GrammarExtractor(), lambda claims: EmptySearch())
        self.data["sections"].append({
            "doc_id": "unrelated", "version": "2028", "section_id": "u",
            "text": "Объект X. Для исполнения Б интервал контроля: 96 месяцев.",
        })
        self.assertEqual(self.cases()["i.2"].recommended_months, 18)

    def test_renamed_ids_and_multiple_incompatible_exceptions(self):
        for row in self.data["sections"]:
            row["doc_id"] = "дар.7" if row["doc_id"] == "P" else row["doc_id"]
            row["text"] = (row["text"].replace("приложение P.", "приложение дар.7.")
                           .replace("Объект X.", "Объект X.7.").replace(" Б", " Б.1"))
        self.assertEqual(self.cases()["i.2"].recommended_months, 18)
        duplicate = dict(self.data["sections"][-1], section_id="p.3")
        duplicate["text"] = duplicate["text"].replace("18", "32")
        self.data["sections"].append(duplicate)
        finding = self.cases()["i.2"]
        self.assertEqual((finding.verdict, finding.rule_id, finding.recommended_months),
                         ("needs_expert", "missing_evidence", None))
        self.assertEqual([e.section_id for e in finding.evidence[-2:]], ["p.2", "p.3"])

    def test_missing_explicit_appendix_and_wrong_units(self):
        self.data["sections"] = [s for s in self.data["sections"] if s["doc_id"] != "P"]
        finding = self.cases()["i.2"]
        self.assertEqual(finding.verdict, "needs_expert")
        self.assertIn("P", finding.reason)
        self.data = example("after")
        self.data["sections"][3]["text"] = self.data["sections"][3]["text"].replace("месяца", "дня")
        self.assertEqual(self.cases()["i.2"].verdict, "needs_expert")

    def test_disagreeing_polarity_in_one_appendix(self):
        denial = dict(self.data["sections"][1], section_id="p.3")
        denial["text"] = denial["text"].replace("исполнение А", "исполнение Б")
        self.data["sections"].append(denial)
        self.assertEqual(self.cases()["i.2"].verdict, "needs_expert")

    def test_cyclic_reference_and_unconfirmed_priority(self):
        general = self.data["sections"][0]
        general["text"] = general["text"].replace("приложение P.", "приложение R.")
        self.assertEqual(self.cases()["i.2"].verdict, "needs_expert")
        general["text"] = "Объект X. Интервал контроля: 12 месяцев."
        uncertain = self.cases()["i.2"]
        self.assertEqual(uncertain.verdict, "needs_expert")
        self.assertIn("связь регламента", uncertain.reason)

    def test_bad_model_quote_and_mixed_versions_rejected(self):
        class BadExtractor(GrammarExtractor):
            def extract(self, section, knowledge):
                return replace(super().extract(section, knowledge), quote="выдуманная цитата")

        analyzer = Analyzer(self.knowledge, BadExtractor(), ScopeSearch)
        with self.assertRaisesRegex(ValueError, "цитату"):
            analyzer.analyze(LocalSnapshot(self.data))
        self.data["sections"][-1]["version"] = "1"
        with self.assertRaisesRegex(ValueError, "несколько редакций"):
            LocalSnapshot(self.data)

    def test_byte_determinism_and_cli_routes(self):
        path = str(EXAMPLES / "after.json")
        first = cli("analyze", path)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, cli("analyze", path).stdout)
        transcript = json.loads(first.stdout)
        self.assertEqual(transcript["context"]["catalog_version"], self.knowledge.catalog_version)
        self.data["sections"].reverse()
        self.assertEqual([f.case_id for f in self.cases().values()],
                         [f["case_id"] for f in transcript["findings"]])
        self.assertEqual(json.loads(cli("why", path, "i.2").stdout)["findings"][0]["rule_id"],
                         "explicit_exception")
        self.assertIn("R-2", json.loads(cli("missing", path, "i.5").stdout)["missing"])
        self.assertNotEqual(cli("why", path, "absent").returncode, 0)
        self.assertNotEqual(cli("analyze", path + ".absent").returncode, 0)


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.analyzer = Analyzer(read_knowledge(DOCS), GrammarExtractor(), ScopeSearch)
        self.before = example("before")
        self.after = example("after")

    def compare(self, old, new):
        result = revise(self.analyzer, LocalSnapshot(old), LocalSnapshot(new))
        self.assertTrue(result.equivalent)
        self.assertEqual(result.reference.findings(), result.incremental.findings())
        return result

    def test_add_and_delete_new_exception_by_scope(self):
        for old, new, value, extractions in (
            (self.before, self.after, 18, 1), (self.after, self.before, 12, 0),
        ):
            with self.subTest(value=value):
                result = self.compare(old, new)
                self.assertEqual([a.case_id for a in result.notifications], ["i.2"])
                self.assertEqual(result.notifications[0].after.recommended_months, value)
                self.assertEqual(result.incremental.work.extracted, extractions)
                self.assertEqual(result.incremental.work.checked, 1)
                self.assertEqual(result.incremental.work.reused_findings, 4)

    def test_union_of_old_and_new_scopes(self):
        new = copy.deepcopy(self.after)
        new["sections"][-1]["text"] = new["sections"][-1]["text"].replace("исполнения Б", "исполнения В")
        result = self.compare(self.after, new)
        self.assertEqual(result.incremental.work.checked, 2)
        self.assertEqual([a.case_id for a in result.notifications], ["i.2", "i.3"])
        self.assertEqual([a.after.recommended_months for a in result.notifications], [12, 18])

    def test_negation_and_previously_missing_reference(self):
        new = copy.deepcopy(self.after)
        new["sections"][-1]["text"] = "Объект X. Исключение не распространяется на исполнение Б."
        result = self.compare(self.after, new)
        self.assertEqual(result.notifications[0].after.rule_id, "general_interval")
        new["sections"].append({
            "doc_id": "R-2", "version": "1", "section_id": "return",
            "text": "Объект Y. Интервал контроля: 24 месяца.",
        })
        result = self.compare(self.after, new)
        self.assertEqual([a.case_id for a in result.notifications], ["i.2", "i.5"])
        self.assertEqual(result.notifications[-1].after.verdict, "compatible")

    def test_address_update_replay_and_section_move(self):
        new = copy.deepcopy(self.after)
        for row in new["sections"]:
            if row["doc_id"] == "P":
                row["version"] = "3"
        result = self.compare(self.after, new)
        self.assertEqual(result.incremental.work.checked, 0)
        self.assertEqual(result.incremental.work.extracted, 0)
        self.assertEqual(result.notifications, ())
        case = result.incremental.cases[Address("I", "i.2")].finding
        self.assertEqual(case.evidence[-1].version, "3")
        repeated = self.analyzer.analyze(LocalSnapshot(new), result.incremental)
        self.assertEqual(alerts(result.incremental, repeated), ())
        new["sections"][-1]["section_id"] = "moved"
        moved = self.compare(self.after, new)
        self.assertEqual(moved.notifications, ())
        self.assertEqual(moved.incremental.cases[Address("I", "i.2")].finding.evidence[-1].section_id, "moved")

    def test_deleted_denial_notifies_even_if_general_rule_still_applies(self):
        new = copy.deepcopy(self.after)
        new["sections"] = [s for s in new["sections"] if s["section_id"] != "p.1"]
        for section in new["sections"]:
            if section["doc_id"] == "P":
                section["version"] = "3"
        changes = self.compare(self.after, new).notifications
        self.assertEqual([(a.case_id, a.reason) for a in changes], [("i.1", "evidence_lost")])

    def test_instruction_moved_between_files_keeps_case_identity(self):
        new = copy.deepcopy(self.after)
        next(s for s in new["sections"] if s["section_id"] == "i.2")["doc_id"] = "J"
        self.assertEqual(self.compare(self.after, new).notifications, ())

    def test_change_in_analysis_context_invalidates_cache(self):
        old = self.analyzer.analyze(LocalSnapshot(self.before))
        revised_model = replace(self.analyzer.knowledge, catalog_version="different")
        new = Analyzer(revised_model, GrammarExtractor(), ScopeSearch).analyze(LocalSnapshot(self.before), old)
        self.assertEqual(new.work.reused_extractions, 0)
        self.assertEqual(new.work.reused_findings, 0)
        self.before["analysis_date"] = "2026-03-01"
        selected = LocalSnapshot(self.before)
        incremental = self.analyzer.analyze(selected, old)
        self.assertEqual(incremental.work.checked, 0)
        self.assertEqual(incremental.findings(), self.analyzer.analyze(selected).findings())

    def test_revisions_cli(self):
        result = cli("revisions", EXAMPLES / "before.json", EXAMPLES / "after.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertNotIn("full_work", output)
        verified = cli("revisions", EXAMPLES / "before.json", EXAMPLES / "after.json", "--verify-full")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(output["alerts"], json.loads(verified.stdout)["alerts"])
        output = json.loads(verified.stdout)
        self.assertTrue(output["equivalent"])
        self.assertLess(output["work"]["checked"], output["full_work"]["checked"])


if __name__ == "__main__":
    unittest.main()
