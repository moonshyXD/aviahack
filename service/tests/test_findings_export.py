"""Public downloads share a disclosure boundary; the original snapshot stays intact."""
import json
import unittest
from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

from service.decisions import review_case
from service.reports import render_report
from service.report_view import HIDDEN

FIELDS = set("doc_a section_a doc_b section_b object type rule_applied unification quote_a quote_b".split())


def source(doc, sec, quote, role):
    return dict(doc_id=doc, section_id=sec, quote=quote, role=role)


class PublicExports(unittest.TestCase):
    def setUp(self):
        self.target = source("doc_07_И", "2.3", "Объект Вал. Интервал контроля: 24 месяца.", "target_instruction")
        self.base = source("doc_03_СТО", "4.1", "Объект Вал. Интервал контроля: 12 месяцев.", "general_requirement")
        self.card = dict(case_id="D17/2.3", verdict="conflict", rule_id="general_interval", type="dates",
                         recommended_months=12, evidence=[self.target, self.base])
        self.saved = {"report": {"findings": [self.card]}}

    def rows(self):
        payload = json.loads(render_report(self.saved, "json"))
        self.assertEqual(set(payload), {"findings"})
        for row in payload["findings"]:
            self.assertEqual(set(row), FIELDS)
        return payload["findings"]

    def test_pair_has_actual_rule_and_exact_quotes_and_handles_legacy(self):
        row, = self.rows()
        self.assertEqual((row["doc_a"], row["section_a"], row["doc_b"], row["section_b"]),
                         ("doc_07_И", "2.3", "doc_03_СТО", "4.1"))
        self.assertEqual((row["quote_a"], row["quote_b"]), (self.target["quote"], self.base["quote"]))
        self.assertEqual(row["object"], "Вал")
        self.assertIn("12", row["unification"])
        self.assertNotIn("ФАП", row["rule_applied"])
        self.card.update(evidence=[self.target], verdict="needs_expert", rule_id="missing_evidence")
        row, = self.rows()
        self.assertEqual((row["doc_b"], row["section_b"], row["quote_b"]), (None, None, None))
        self.saved["report"]["findings"] = []
        self.assertEqual(self.rows(), [])

    def test_decisive_exception_excludes_weaker_and_contextual_citations(self):
        exc = source("P84", "73", "Для исполнения Б интервал контроля: 18 месяцев.", "exception")
        self.card.update(evidence=[self.target, self.base, exc, self.base], basis_indices=[2],
                         rule_id="explicit_exception", verdict="compatible")
        row, = self.rows()
        self.assertEqual((row["doc_b"], row["section_b"], row["quote_b"]), ("P84", "73", exc["quote"]))
        self.assertIn("Совместимо", row["unification"])

    def test_compatible_can_require_a_human_and_edition_address_survives(self):
        self.base.update(section_id="@edition", role="edition", quote="Масса более 3000 г.")
        self.card.update(rule_id="current_reference", verdict="compatible", expert_review={
            "required": True, "reason_code": "uncertain_authority", "question": "Уточнить приоритет."
        })
        row, = self.rows()
        self.assertEqual(review_case(self.card)["actions"], ["referred"])
        self.assertIn("приоритет", row["unification"])
        self.assertNotIn("Изменения не требуются", row["unification"])
        self.assertEqual((row["section_b"], row["quote_b"]), ("@edition", "Масса более 3000 г."))
        for fmt in ("html", "docx"):
            data = render_report(self.saved, fmt)
            if fmt == "docx":
                with ZipFile(BytesIO(data)) as archive:
                    data = archive.read("word/document.xml")
            for expected in ("@edition", row["quote_b"], "Требуется решение эксперта"):
                self.assertIn(expected.encode(), data)

    def test_latest_editor_action_uses_only_disclosable_wording(self):
        wording = "Проводить проверку каждые 18 месяцев."
        self.saved["decisions"] = [dict(case_id=self.card["case_id"], action="rejected"),
                                   dict(case_id=self.card["case_id"], action="modified", after_text=wording)]
        self.assertIn(wording, self.rows()[0]["unification"])
        self.saved["decisions"][-1]["after_text"] += " Контакт: reviewer@example.invalid"
        self.assertIn(HIDDEN, self.rows()[0]["unification"])
        self.assertNotIn("reviewer", self.rows()[0]["unification"])

    def test_all_six_types_and_hierarchy_are_taken_from_the_saved_decision(self):
        for kind, title in (("dates", "даты и сроки"), ("numeric", "числовое значение"),
                            ("units", "единицы измерения"), ("revision", "редакция"),
                            ("modality", "обязательность"), ("terminology", "терминология")):
            with self.subTest(kind=kind):
                self.card.update(type=kind, rule_id="norm_priority", priority_documents=["doc_03_СТО"])
                row, = self.rows()
                self.assertEqual(row["type"], title)
                self.assertIn("doc_03_СТО", row["rule_applied"])
                self.assertNotIn("ФАП", row["rule_applied"])

    def test_private_data_in_all_outbound_fields_is_withheld_without_mutating_sources(self):
        name, contact, phone = "Анна Тестова", "private@example.invalid", "+7 (999) 123-45-67"
        self.card.update(object_id=name, case_id=name, proposal=phone, reason=contact)
        self.target.update(doc_id=name, section_id=contact, quote=self.target["quote"]+" "+phone, source_file=name+".txt")
        self.saved.update(files=[dict(name=name+".pdf", title=name, source_url="https://example.invalid/"+contact)],
                          decisions=[dict(action="modified", editor=name, created_at=None, source_file=name,
                                          case_id=name, original_text=name, question=phone, before_text=name,
                                          after_text=contact, version="1", proposal=None)])
        self.saved["report"].update(warnings=[phone], coverage=dict(unprocessed=[dict(source_file=name, reason=contact)]))
        original = deepcopy(self.saved)
        row, = self.rows()
        self.assertEqual((row["quote_a"], row["quote_b"], row["object"]), (HIDDEN, self.base["quote"], None))
        self.assertNotEqual(row["doc_a"], name)
        for fmt in ("json", "html", "docx"):
            data = render_report(self.saved, fmt)
            if fmt == "docx":
                with ZipFile(BytesIO(data)) as archive:
                    self.assertIsNone(archive.testzip())
                    data = b"\n".join(archive.read(k) for k in archive.namelist())
            for value in (name, contact, phone):
                self.assertNotIn(value.encode(), data)
            self.assertIn(self.base["quote"].encode(), data)
        self.assertEqual(original, self.saved)
