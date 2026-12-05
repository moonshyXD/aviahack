from pathlib import Path
import tempfile
import unittest

from agent.__main__ import snapshot
from agent.action_deadlines import parse_action_deadline
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer


# A fictional, self-contained directive keeps these regression tests offline.
DIRECTIVE = """EASA AD No.: 2000-9999
Page 1 of 1
Effective Date: 01 January 2000
Applicability:
Model X with modification Z.
Definitions:
Required Action(s) and Compliance Time(s):
Required as indicated by this AD, unless the action(s) required by this AD have been already accomplished:
Equipment Replacement:
(1) Within 3 months after the effective date of this AD, replace the RX-1.
(2) Installation of assembly B is an acceptable method to comply with paragraph (1) of this AD.
"""


class ActionDeadlines(unittest.TestCase):
    def finding(self, instruction, directive=DIRECTIVE):
        analyzer = Analyzer(read_knowledge(Path("docs/agent")), GrammarExtractor(), ScopeSearch)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ad.txt").write_text(directive)
            (root / "manual.txt").write_text("Инструкция I86\nОснование: EASA AD 2000-9999, п. 1\n1. " + instruction)
            card, = analyzer.analyze(snapshot(root, "2024-01-01")).findings()
            return card

    def test_action_and_start_event_are_shared_between_languages(self):
        for text, expected in [
            ("Replace the RX-1 within four months after the effective date of this AD.", "conflict"),
            ("Замените RX-1 в течение трех месяцев после вступления директивы в силу.", "compatible"),
            ("В течение 2 месяцев со дня вступления директивы в силу заменить RX-1.", "compatible"),
        ]:
            with self.subTest(text=text):
                card = self.finding(text)
                self.assertEqual(card.verdict, expected)
                self.assertTrue(any(e.role == "general_requirement" and e.section_id == "1" and e.scope_quote == "Page 1 of 1"
                                    and e.quote in DIRECTIVE for e in card.evidence))
                self.assertTrue(any(e.role == "alternative_method" and "assembly B" in e.quote for e in card.evidence))

    def test_second_independent_action_does_not_change_the_first_deadline(self):
        source = DIRECTIVE + "(3) Within 2 days after the effective date of this AD, check the RX-1.\n"
        card = self.finding("Replace the RX-1 within four months after the effective date of this AD.", source)
        self.assertEqual(card.verdict, "conflict")
        self.assertFalse(any(e.section_id == "3" for e in card.evidence))

    def test_unrelated_or_ambiguous_requirements_stay_unresolved(self):
        for text in [
            "Replace the RX-2 within four months after the effective date of this AD.",
            "Inspect the RX-1 within four months after the effective date of this AD.",
            "Do not replace the RX-1 within four months after the effective date of this AD.",
            "Replace the RX-1 within four months after installation.",
            "If the sensor fails, replace the RX-1 within four months after the effective date of this AD.",
            "Replace the RX-1 within 750 flight hours or six months, whichever occurs first.",
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.finding(text).verdict, "needs_expert")

    def test_incomplete_or_amended_source_requires_review(self):
        target = "Replace the RX-1 within four months after the effective date of this AD."
        for source in [DIRECTIVE.replace("Page 1 of 1", "Page 1 of 2"),
                       DIRECTIVE.replace("Equipment Replacement:", "For Group A:"),
                       DIRECTIVE + "(3) The deadline in paragraph (1) may be extended.\n",
                       DIRECTIVE.replace("Installation of assembly B", "An extension of 6 months")]:
            with self.subTest(source=source):
                self.assertEqual(self.finding(target, source).verdict, "needs_expert")

    def test_mmel_action_keeps_all_required_steps(self):
        time = "Within 3 months after the effective date of this AD, "
        action = "implement the instructions of the MMEL items, inform all flight crews, and thereafter operate the aeroplane accordingly."
        self.assertIsNotNone(parse_action_deadline(time + action))
        self.assertIsNone(parse_action_deadline(time + action.replace("all flight crews", "some flight crews")))
        self.assertIsNone(parse_action_deadline(time + action.replace("inform all flight crews, and ", "")))
