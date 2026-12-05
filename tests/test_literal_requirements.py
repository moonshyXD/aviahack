import unittest

from agent.natural import extract_value


class LiteralRequirementTests(unittest.TestCase):
    def test_limit_is_preserved_when_clock_duration_is_bounded(self):
        value = extract_value("Длительность такта не более 500 миллисекунд.", ())
        self.assertEqual((value["unit"], value["operator"]), ("ms", "le"))

    def test_unknown_precondition_is_not_unconditional_permission(self):
        text = "Если упаковка запечатана, конверт можно упаковать без закладки."
        self.assertIsNone(extract_value(text, ()))

    def test_negated_placement_does_not_authorize_placement(self):
        text = "Не закрепите ленту образца на правой кромке планшета."
        self.assertIsNone(extract_value(text, ()))

    def test_identifiers_keep_case_and_punctuation(self):
        value = extract_value("Поле «ИД» должно в точности содержать строку «Ab&<X>».", ())
        self.assertEqual(value["amount"], "Ab&<X>")
