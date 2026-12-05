import copy
import unittest

from evals.arena_text.check import HERE, assess, load_suite


class OracleChecks(unittest.TestCase):
    def setUp(self):
        self.suite = load_suite(HERE)
        self.paths = {key: HERE / "documents" / doc["file"]
                      for key, doc in self.suite["documents"].items()}
        self.report = {"findings": [], "coverage": {"unprocessed": []}, "warnings": []}
        for item in self.suite["requirements"]:
            target = self.evidence(item["target"], "target_instruction")
            if item["verdict"] == "unprocessed":
                self.report["coverage"]["unprocessed"].append(target)
                self.report["warnings"].append("В пункте указан утраченный источник.")
                continue
            evidence = [target]
            if item["basis"]:
                evidence.append(self.evidence(item["basis"], "general_requirement"))
            self.report["findings"].append({
                "case_id": item["target"], "type": (item["types"] or ["dates"])[0],
                "severity": "medium", "confidence": 0.8, "verdict": item["verdict"],
                "evidence": evidence,
            })

    def evidence(self, key, role):
        doc_id, section = key.split("/")
        doc = self.suite["documents"][doc_id]
        return {"doc_id": doc_id, "version": doc["version"], "section_id": section,
                "source_file": doc["file"], "quote": doc["sections"][section], "role": role}

    def errors(self, report):
        return assess(report, self.suite, self.paths)[0]

    def test_complete_source_grounded_report(self):
        self.assertEqual(self.errors(self.report), [])

    def test_semantic_and_locator_errors(self):
        mutations = [
            ("вердикт", "verdict", "compatible"),
            ("тип", "type", "terminology"),
            ("идентификатор", "case_id", None),
        ]
        for name, field, value in mutations:
            with self.subTest(name):
                report = copy.deepcopy(self.report)
                report["findings"][0][field] = value
                self.assertTrue(self.errors(report))
        for field, value in [("section_id", "2.2"), ("version", "2"),
                             ("doc_id", "I56"), ("role", "general_requirement"),
                             ("source_file", "кладовая.txt"), ("quote", "Объект Ярус.")]:
            with self.subTest(field):
                report = copy.deepcopy(self.report)
                report["findings"][0]["evidence"][0][field] = value
                self.assertTrue(self.errors(report))

    def test_silent_omission_and_duplicates(self):
        report = copy.deepcopy(self.report)
        report["coverage"]["unprocessed"] = []
        self.assertTrue(self.errors(report))
        report = copy.deepcopy(self.report)
        report["findings"].append(report["findings"][0])
        self.assertTrue(self.errors(report))
        report = copy.deepcopy(self.report)
        report["findings"].pop()
        self.assertTrue(self.errors(report))

    def test_joined_lines_are_not_verbatim(self):
        report = copy.deepcopy(self.report)
        card = next(row for row in report["findings"] if row["case_id"] == "I56/2.1")
        quote = card["evidence"][0]["quote"]
        self.assertIn("\n", quote)
        card["evidence"][0]["quote"] = quote.replace("\n", " ")
        self.assertTrue(self.errors(report))


if __name__ == "__main__":
    unittest.main()
