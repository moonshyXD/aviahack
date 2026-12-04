import csv
import io
import unittest
from contextlib import redirect_stdout

from evals.public_documents import check


class PublicDocumentOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sections = check.sources()
        with (check.HERE / "expectations.tsv").open(encoding="utf-8", newline="") as stream:
            cls.rows = list(csv.DictReader(stream, delimiter="\t"))

    def test_oracle_has_one_decision_per_instruction_on_each_date(self):
        targets = {f"{doc}/{point}" for doc, _, point in self.sections
                   if doc in {"I31", "I82"} and point.startswith("2.")}
        self.assertEqual(len(targets), 10)
        for phase in check.DATES:
            rows = [row for row in self.rows if row["date"] in {"both", phase}]
            self.assertCountEqual([row["target"] for row in rows], targets)
            for row in rows:
                for ref in row["basis"].split():
                    if ref != "-":
                        version = "1" if phase == "before" else "2"
                        doc, edition, points = ref.replace("current", version).split("/")
                        for point in points.split("|"):
                            self.assertIn((doc, edition, point), self.sections)

    def mass_finding(self):
        evidence = []
        for address, role in [(("I31", "1", "2.2"), "target_instruction"),
                              (("R47", "1", "1.2"), "general_requirement")]:
            filename, paragraph = self.sections[address]
            doc, version, section = address
            evidence.append(dict(doc_id=doc, version=version, section_id=section,
                                 role=role, source_file=filename, quote=paragraph))
        return dict(case_id="I31/2.2", verdict="compatible", type="units", severity="info",
                    confidence="high", evidence=evidence)

    def test_mass_equality_requires_literal_limit_from_correct_file_and_version(self):
        row = next(row for row in self.rows if row["target"] == "I31/2.2")
        self.assertEqual(check.check_row(self.mass_finding(), row, "before", self.sections), [])
        for key, value in (("source_file", "instruktsiya_tsekh.txt"), ("version", "2"),
                           ("quote", "не должна превышать 2500 г"), ("quote", "2,5 кг")):
            with self.subTest(key=key, value=value):
                card = self.mass_finding()
                card["evidence"][1][key] = value
                self.assertTrue(check.check_row(card, row, "before", self.sections))

    def test_same_section_number_and_bad_card_fields_are_detected(self):
        card = self.mass_finding()
        card.update(case_id="I82/2.2", confidence="maybe")
        report = check.Report()
        output = io.StringIO()
        with redirect_stdout(output):
            check.check_snapshot(report, "after", {"findings": [card]}, self.rows, self.sections)
        self.assertIn("confidence='maybe'", output.getvalue())
        self.assertIn("нет доказательства I82/1/2.2", output.getvalue())

    def test_duplicate_alerts_fail_even_when_transition_is_repeatable(self):
        cards = [dict(case_id=target) for target in sorted(check.CHANGED)]
        alerts = [dict(case_id=card["case_id"], reason="decision_changed", before=card, after=card)
                  for card in cards]
        result = dict(findings=cards, equivalent=True, alerts=[*alerts, alerts[0]])
        after = dict(findings=cards, equivalent=True, alerts=[])
        report = check.Report()
        with redirect_stdout(io.StringIO()):
            check.check_transition(report, [result, result], after, {"before": after, "after": after})
        self.assertEqual(report.counts["FAIL"], 2)

    def test_unsupported_control_needs_an_addressed_warning(self):
        row = next(row for row in self.rows if row["target"] == "I31/2.4")
        for warning_doc, expected in (("I31", "BLOCKED"), ("I82", "FAIL")):
            warning = dict(doc_id=warning_doc, section_id="2.4", reason="Не разобрана модальность")
            payload = dict(findings=[], coverage=dict(unprocessed=[warning]))
            output = io.StringIO()
            with redirect_stdout(output):
                check.check_snapshot(check.Report(), "before", payload, [row], self.sections)
            self.assertRegex(output.getvalue(), rf"{expected}\s+before / I31/2\.4 / modality_control")


if __name__ == "__main__":
    unittest.main()
