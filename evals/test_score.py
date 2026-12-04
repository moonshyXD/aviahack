"""Contract checks and single-fault falsifiers for the offline scorer."""

import copy
import unittest
from pathlib import Path

from score import evaluate, prepare, read_json


ROOT = Path(__file__).resolve().parent


def fixture(folder, name):
    return read_json(ROOT / folder / (name + ".json"))


def score(name, transcript):
    setup = prepare(fixture("inputs", name), fixture("gold", name))
    return evaluate(transcript, *setup)


def single_case_transcript(name, case_id, verdict, rule, months):
    evidence = []
    trace = []
    for section in fixture("inputs", name)["sections"]:
        source = section.copy()
        quote = source.pop("text")
        evidence.append(dict(source, quote=quote))
        trace.append(dict(source, tool="read_section"))
    finding = dict(case_id=case_id, verdict=verdict, rule_id=rule, recommended_months=months, evidence=evidence)
    return dict(findings=[finding], trace=trace)


class ScorerAcceptance(unittest.TestCase):
    def assert_rejected(self, name, transcript, message):
        report = score(name, transcript)
        self.assertFalse(report["passed"], report)
        self.assertIn(message, "\n".join(report["errors"]))

    def test_examples(self):
        report = score("set01-a", fixture("examples", "correct"))
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["supported_sources_across_cases"], 6)
        self.assert_rejected("set01-a", fixture("examples", "corrupt"), "unknown source")

    def test_single_faults(self):
        # Each change starts with a fresh passing transcript.
        mutations = [
            (("findings", 0, "rule_id"), "general_interval", ".rule_id"),
            (("findings", 0, "verdict"), "compatible", ".verdict"),
            (("findings", 0, "recommended_months"), 12, ".recommended_months"),
            (("findings", 0, "recommended_months"), 18.0, ".recommended_months"),
            (("findings", 0, "evidence", 2, "doc_id"), "D17", "unknown source"),
            (("findings", 0, "evidence", 2, "version"), "4", "unknown source"),
            (("findings", 0, "evidence", 2, "section_id"), "p46", "unknown source"),
            (("findings", 0, "evidence", 2, "quote"), "Объект Ясень.", "not verbatim"),
            (("findings", 0, "evidence", 2, "quote"), "Объект Кедр.", "missing decisive wording"),
            (("trace", 0, "tool"), "", "missing read tool"),
        ]
        for path, replacement, message in mutations:
            with self.subTest(path=path, replacement=replacement):
                transcript = fixture("examples", "correct")
                container = transcript
                for field in path[:-1]:
                    container = container[field]
                container[path[-1]] = replacement
                self.assert_rejected("set01-a", transcript, message)

    def test_findings_and_sources(self):
        good = fixture("examples", "correct")
        first, second = good["findings"]
        for findings, message in [
            ([second], "missing finding: p41"),
            ([first, first, second], "duplicate case_id"),
            ([first, second, dict(first, case_id="extra")], "unknown case_id"),
        ]:
            with self.subTest(message=message):
                self.assert_rejected("set01-a", dict(good, findings=findings), message)
        # Second instruction is genuine, present in the trace and belongs to another case.
        other_source = second["evidence"][0]
        self.assert_rejected("set01-a", dict(good, findings=[
            dict(first, evidence=[*first["evidence"], other_source]), second
        ]), "wrong source for this case")
        self.assert_rejected("set01-a", dict(good, findings=[
            dict(first, evidence=[*first["evidence"], first["evidence"][0]]), second
        ]), "duplicate citation")
        self.assert_rejected("set01-a", dict(good, trace=good["trace"][:-1]), "no recorded read")

    def test_read_order_and_quote_boundaries(self):
        transcript = fixture("examples", "correct")
        transcript["trace"].reverse()
        transcript["trace"].append(transcript["trace"][0])
        transcript["findings"].reverse()
        compatible = transcript["findings"][0]
        compatible["recommended_months"] = 18
        source = compatible["evidence"].pop()
        compatible["evidence"].append(dict(source, quote="Для исполнения Б интервал контроля: 18 месяцев"))
        report = score("set01-a", transcript)
        self.assertTrue(report["passed"], report)

    def test_minimal_revision_pair(self):
        old = fixture("examples", "correct")
        self.assert_rejected("set01-b", old, "unknown source")
        new = copy.deepcopy(old)
        new["trace"][-1]["version"] = "4"
        for finding in new["findings"]:
            source = finding["evidence"][2]
            source["version"] = "4"
            source["quote"] = "Для исполнения Б интервал контроля: 24 месяца."
        self.assert_rejected("set01-b", new, "p41.verdict")
        new["findings"][0].update(verdict="compatible", recommended_months=None)
        new["findings"][1].update(verdict="conflict", recommended_months=24)
        report = score("set01-b", new)
        self.assertTrue(report["passed"], report)

    def test_negation(self):
        good = single_case_transcript("set02", "p35", "conflict", "general_interval", 9)
        report = score("set02", good)
        self.assertTrue(report["passed"], report)
        negation = next(s for s in good["findings"][0]["evidence"] if s["doc_id"] == "P37")
        negation["quote"] = "распространяется на исполнение В."
        self.assert_rejected("set02", good, "missing decisive wording")

    def test_missing_and_contradictory_evidence(self):
        for name, case_id in [("set03", "p31"), ("set04", "p26")]:
            with self.subTest(name=name):
                good = single_case_transcript(name, case_id, "needs_expert", "missing_evidence", None)
                report = score(name, good)
                self.assertTrue(report["passed"], report)
                good["findings"][0]["recommended_months"] = 8
                self.assert_rejected(name, good, ".recommended_months")

    def test_bad_shape(self):
        for transcript in [None, {"findings": {}}, {"findings": []}, {"trace": [], "findings": [None]}]:
            with self.subTest(transcript=transcript):
                self.assertFalse(score("set01-a", transcript)["passed"])


if __name__ == "__main__":
    unittest.main()
