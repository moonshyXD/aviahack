from pathlib import Path
import tempfile
import unittest

from agent.__main__ import snapshot
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer


class EnglishIntervals(unittest.TestCase):
    def finding(self, general, target, instruction="Work instruction I81", header="Object: logbook",
                basis="Basis: regulation R81"):
        analyzer = Analyzer(read_knowledge(Path("docs/agent")), GrammarExtractor(), ScopeSearch)
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            (root / "r.txt").write_text(general)
            (root / "i.txt").write_text(f"{instruction}\n{header}\n{basis}\n8. {target}")
            found, = analyzer.analyze(snapshot(root, "2024-04-01")).findings()
            return found

    rule = "Regulation R81\nObject: logbook\n2. The logbook shall be inspected at intervals not exceeding 12 months."

    def test_stricter_period_and_word_order(self):
        for amount, verdict in [(10, "compatible"), (12, "compatible"), (13, "conflict")]:
            with self.subTest(amount=amount):
                card = self.finding(self.rule, f"Inspect the logbook every {amount} months.")
                self.assertEqual(card.verdict, verdict)
                self.assertIn("not exceeding 12 months", card.evidence[1].quote)

    def test_russian_instruction_english_basis(self):
        card = self.finding(self.rule, "Проверяйте журнал каждые 18 месяцев.", "Инструкция I81",
                            "Объект: журнал", "Основание: регламент R81")
        self.assertEqual(card.verdict, "conflict")

    def test_english_instruction_russian_basis(self):
        general = "Регламент R81\nОбъект: журнал\n2. Между проверками журнала должно пройти не более 12 месяцев."
        self.assertEqual(self.finding(general, "Check the logbook every 1 year.").verdict, "compatible")

    def test_different_action_or_object_or_condition(self):
        for text in ("Store the logbook every 12 months.", "Inspect the pump every 12 months.",
                     "Inspect the logbook every 12 months unless the cover is damaged.",
                     "Do not inspect the logbook every 12 months."):
            with self.subTest(text=text):
                self.assertEqual(self.finding(self.rule, text).verdict, "needs_expert")

    def test_regulation_with_unsupported_condition(self):
        rule = self.rule.rstrip(".") + " if the pump is installed."
        self.assertEqual(self.finding(rule, "Inspect the logbook every 12 months.").verdict, "needs_expert")

    def test_partial_second_rule_blocks_compatible(self):
        rule = self.rule + "\n3. The logbook shall be inspected every 6 months if the pump is installed."
        self.assertEqual(self.finding(rule, "Inspect the logbook every 12 months.").verdict, "needs_expert")

    def test_limit_with_spelled_number(self):
        general = "Regulation R81\nObject: logbook\n2. The interval between inspections of the logbook must not exceed one year."
        self.assertEqual(self.finding(general, "Check the logbook once every twelve months.").verdict, "compatible")
