import unittest

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from agent.__main__ import coverage, snapshot
from agent.adapters import ScopeSearch, read_knowledge
from agent.model_extraction import ModelExtractor
from agent.usecases import Analyzer
from agent.easa import easa_record
from agent.easa_coverage import describe_clause


HEADER = "EASA AD No.: 2000-9999R3\n"
BODY = "Effective Date: Revision 3: 15 December 2025\nRevision 2: 03 December 2025\n"
CLAUSE = "(1) For Group 1 aeroplanes: Within 6 months, inspect the part as defined in Table 1."


def parse(pages):
    return easa_record("\n".join(pages), "fixture.pdf", physical_pages=pages)


class EasaCoverage(unittest.TestCase):
    def test_revision_date_and_physical_appendix_pages(self):
        pages = [HEADER + "Page 1 of 2\n" + BODY + CLAUSE, HEADER + "Appendix\nTable 1 – Groups"]
        record = parse(pages)
        self.assertEqual(record["version"], "2025-12-15")
        clauses = {r["section_id"]: r for r in record["sections"]}
        self.assertEqual(clauses["1"]["physical_page"], 1)
        self.assertEqual(clauses["page-2"]["physical_page"], 2)
        self.assertIn("Table 1", clauses["page-2"]["text"])
        self.assertNotIn(clauses["1"]["role"], {"easa_limit", "easa_action_limit"})

    def test_original_date_note_and_revision_history(self):
        text = HEADER.replace("R3", "R1") + "Page 1 of 1\nEffective Date: 29 October 2025 (same as original issue)\n" + CLAUSE
        self.assertEqual(parse([text])["version"], "2025-10-29")
        self.assertEqual(parse([HEADER + "Page 1 of 1\n" + BODY + "Revision 3: 16 December 2025\n" + CLAUSE])["version"], "не указана")

    def test_multiline_effective_date_remains_readable(self):
        for field in ("Effective Date:\n 15 December 2025", "Effective Date: \n\nRevision 3: 15 December 2025"):
            with self.subTest(field=field):
                record = parse([HEADER + "Page 1 of 1\n" + field + "\n" + CLAUSE])
                self.assertEqual(record["version"], "2025-12-15")
                self.assertIn("1", [row["section_id"] for row in record["sections"]])

    def test_date_note_cannot_override_conflicting_history_for_current_revision(self):
        field = "Effective Date: 29 October 2025 (same as original issue)\nRevision 1: 30 October 2025\n"
        record = parse([HEADER.replace("R3", "R1") + "Page 1 of 1\n" + field + CLAUSE])
        self.assertEqual(record["version"], "не указана")
        self.assertEqual(record["sections"][0]["section_id"], "unverified-document")

    def test_review_hints_preserve_qualification_and_source_text(self):
        text = ("For Group 4 aeroplanes: From the effective date of this AD, it is allowed to modify an aeroplane, "
                "provided that, before next flight, paragraph (1) is implemented.")
        reason, quote = describe_clause(text)
        for word in ("разрешение", "Group 4", "before next flight", "paragraph (1)"):
            self.assertIn(word, reason)
        self.assertEqual(quote, text)

    def test_model_review_quotes_are_exact_and_do_not_create_a_comparable_rule(self):
        def read(text, role, timeout):
            return dict(status="uncertain", conditions=[], review={
                "group": "Group 1", "reference": "Table 1", "deadline": "Within 7 months"})

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "AD.txt"
            path.write_text(HEADER + "Page 1 of 1\n" + BODY + CLAUSE)
            engine = Analyzer(read_knowledge(Path("docs/agent")), ModelExtractor(SimpleNamespace(read=read), "test"), ScopeSearch)
            run = engine.analyze(snapshot(path, "2026-12-05"))
            row, = coverage(run)["unprocessed"]
            self.assertEqual(row["model_quotes"], ["Group 1", "Table 1"])
            self.assertFalse(coverage(run)["recognized"])
            self.assertFalse(list(run.findings()))

    def test_untrusted_edition_or_pagination_never_becomes_a_verified_clause(self):
        first = HEADER + "Page 1 of 2\n" + BODY + CLAUSE
        last = HEADER + "Page 2 of 2\nAppendix"
        for pages in ([first.replace("Revision 3:", "Revision 1:"), last],
                      [first.replace("15 December", "31 February"), last],
                      [first, last.replace("Page 2", "Page 1")], [last, first],
                      [first.replace("of 2", "of 3"), last], [first, ""]):
            with self.subTest(pages=pages):
                rows = parse(pages)["sections"]
                self.assertTrue(any(r["section_id"] == "unverified-document" for r in rows))
                self.assertFalse(any(r["role"] in {"easa_limit", "easa_action_limit"} for r in rows))
