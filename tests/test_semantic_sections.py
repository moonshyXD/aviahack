import tempfile
import unittest
from pathlib import Path

from agent.__main__ import snapshot, transcript
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer


class SemanticSectionsTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.knowledge = read_knowledge(Path(__file__).resolve().parents[1] / "docs" / "agent")

    def write(self, name, body):
        (self.root / name).write_bytes(body.encode())

    def report(self):
        source = snapshot(self.root, "2026-12-05")
        run = Analyzer(self.knowledge, GrammarExtractor(), ScopeSearch).analyze(source)
        report = transcript(run, source)
        for finding in report["findings"]:
            for citation in finding["evidence"]:
                self.assertIn(citation["quote"], (self.root / citation["source_file"]).read_bytes().decode())
        return report

    def pair(self, label_a, value_a, label_b, value_b, extra=""):
        self.write("basis.md", f"# Стандарт R42\r\n\r\n## 4.2. {label_a}\r\n\r\n{label_a} — **{value_a}**.\r\n{extra}")
        self.write("target.md", f"# Инструкция I42\n\n## 7.3. {label_b}\n\n{label_b} — **{value_b}**.\n")

    def test_conflict_for_new_named_object_keeps_numbered_sections_and_quotes(self):
        label = "Масса упаковки на отправление"
        self.pair(label, "12 кг", label, "15 кг")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "conflict")
        pair = {(e["source_file"], e["section_id"]): e["quote"] for e in result["evidence"]}
        self.assertIn("**12 кг**", pair["basis.md", "4.2"])
        self.assertIn("**15 кг**", pair["target.md", "7.3"])

    def test_equivalent_units_and_grouped_digits(self):
        label = "Масса упаковки на отправление"
        self.pair(label, "12 кг", label, "12\u202f000 г")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "compatible")

    def test_different_capacity_scopes_have_no_decisive_match(self):
        self.pair("Масса упаковки на отправление", "12 кг", "Масса упаковки на контейнер", "15 кг")
        self.assertFalse(any(f["verdict"] in {"compatible", "conflict"} for f in self.report()["findings"]))

    def test_heading_and_fenced_example_do_not_become_requirements(self):
        self.write("basis.md", "# Стандарт R42\n\n## 4.2. Масса упаковки на отправление\n\n"
                   "```text\nМасса упаковки на отправление — 12 кг.\n```\n")
        self.write("target.md", "# Инструкция I42\n\n## 4.2. Масса упаковки на отправление\n")
        self.assertEqual(self.report()["findings"], [])

    def test_two_minima_share_feasible_values(self):
        for name, value in (("primary", 50), ("secondary", 60)):
            self.write(name + ".md", f"# Стандарт {name}\n\n## 2. Толщина обшивки\n\n"
                       f"Толщина обшивки — не менее {value} мм.\n")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "compatible")
        self.assertIn("≥ 60", result["reason"])

    def test_heading_exclusion_blocks_winter_and_has_separate_literal_evidence(self):
        label = "Масса упаковки на отправление"
        for marker in ("#", "##"):
            heading = f"{marker} 2. Обработка, кроме зимнего периода"
            self.write("basis.md", f"# Стандарт R42\n\n{heading}\n\n### 4.2. {label}\n\n{label} — 12 кг.\n")
            self.write("target.md", f"# Инструкция I42\n\n## 7. Зимний период\n\n### 7.3. {label}\n\n{label} — 15 кг.\n")
            result, = self.report()["findings"]
            self.assertEqual(result["verdict"], "needs_expert")
            scope, = [e for e in result["evidence"] if e["quote"] == heading]
            self.assertNotEqual(scope["section_id"], "4.2")
            self.assertEqual(scope["role"], "applicability_context")

    def test_short_value_inherits_heading_and_sibling_does_not_inherit_exclusion(self):
        label = "Масса упаковки на отправление"
        self.write("basis.md", f"# Стандарт R42\n\n## 2. Кроме зимнего периода\n\n"
                   f"### 2.1. {label}\n\n12 кг.\n\n## 3.1. Длина конверта\n\n20 см.\n")
        self.write("target.md", "# Инструкция I42\n\n## 7.3. Длина конверта\n\nДлина конверта — 21 см.\n")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "conflict")
        self.assertTrue(any(e["quote"] == "## 3.1. Длина конверта" for e in result["evidence"]))
        self.assertFalse(any("зимнего" in e["quote"] for e in result["evidence"]))

    def test_example_and_missing_scope_cannot_decide(self):
        self.write("guide.md", "# Руководство к примеру\n\n## Пример\n\n"
                   "### 2. Масса упаковки\n\nМасса упаковки — 21 кг.\n")
        self.pair("Масса упаковки", "12 кг", "Масса", "15 кг")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "needs_expert")
        self.assertIn("объект", result["reason"])
        self.assertFalse(any(e["source_file"] == "guide.md" for e in result["evidence"]))

    def test_two_norms_can_cite_separate_headings_for_bare_values(self):
        for name, value in (("primary", 50), ("secondary", 60)):
            self.write(name + ".md", f"# Стандарт {name}\n\n## 2. Минимальная толщина обшивки\n\n{value} мм.\n")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "compatible")
        self.assertEqual(sum(e["role"] == "applicability_context" for e in result["evidence"]), 2)

    def test_prose_exception_in_parent_carries_its_own_address(self):
        label = "Масса упаковки на отправление"
        scope = "Исключение действует при минусовой температуре."
        self.write("basis.md", f"# Стандарт R42\n\n## 2. Упаковка\n\n{scope}\n\n### 4.2. {label}\n\n{label} — 12 кг.\n")
        self.write("target.md", f"# Инструкция I42\n\n## 7.3. {label}\n\n{label} — 15 кг.\n")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "needs_expert")
        self.assertTrue(any(e["quote"] == scope and e["section_id"] != "4.2" for e in result["evidence"]))

    def test_markdown_and_plain_norm_share_the_grounded_object(self):
        label = "Масса упаковки на отправление"
        self.write("basis.txt", f"Стандарт R42\n4.2. {label} — 12 кг.\n")
        self.write("target.md", f"# Инструкция I42\n\n## 7.3. {label}\n\n{label} — 15 кг.\n")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "conflict")

    def test_fenced_directive_and_flat_list_do_not_join_across_a_quote(self):
        from agent.document_input import document_record
        body = ("# Стандарт R42\r\n\r\n1. Масса груза — 10 кг.\r\n\r\n"
                "```text\r\nEASA AD No.: 2025-1234\r\nEffective Date: 01 July 2025\r\n```\r\n\r\n"
                "Отдельный абзац.\r\n")
        self.write("basis.md", body)
        doc, _ = document_record(self.root / "basis.md")
        self.assertEqual(doc["doc_id"], "R42")
        for row in doc["sections"]:
            self.assertIn(row["text"], body)
            self.assertNotIn("2025-1234", row["text"])

    def test_second_h1_example_is_inert(self):
        self.write("basis.md", "# Стандарт R42\n\n# Пример\n\n## Масса упаковки\n\nМасса упаковки — 20 кг.")
        self.write("target.md", "# Инструкция I42\n\n## Масса упаковки\n\nМасса упаковки — 23 кг.")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "needs_expert")
        self.assertFalse(any(e["source_file"] == "basis.md" for e in result["evidence"]))

    def test_two_norms_under_same_season_have_conflict_and_scope_citations(self):
        parent = "## Для рейсов зимой"
        for name, value in (("primary", 12), ("secondary", 15)):
            self.write(name + ".md", f"# Стандарт {name}\n\n{parent}\n\n### 2. Масса упаковки\n\nМасса упаковки — {value} кг.")
        result, = self.report()["findings"]
        self.assertEqual(result["verdict"], "conflict")
        self.assertEqual({e["source_file"] for e in result["evidence"] if e["quote"] == parent}, {"primary.md", "secondary.md"})

    def test_missing_object_keeps_number_and_reports_which_field_is_missing(self):
        self.write("target.md", "# Инструкция I42\n\n## Масса\n\n15 кг.")
        source = snapshot(self.root)
        run = Analyzer(self.knowledge, GrammarExtractor(), ScopeSearch).analyze(source)
        target, = [c for c in run.claims.values() if c.kind == "instruction"]
        self.assertEqual((target.parameter, target.amount, target.unit, target.object_id), ("масса", "15", "kg", ""))
        self.assertIn("объект", next(iter(run.findings())).reason)
