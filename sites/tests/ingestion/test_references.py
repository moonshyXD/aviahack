import unittest

from ingestion.domain import Edition, Fragment
from ingestion.references import extract_references


class ReferenceExtractionTests(unittest.TestCase):
    def test_same_text_and_exact_offsets_across_fragment_formats(self):
        edition = Edition("manual", "I82", "1", None, None, {})
        target = "п. 4.2 регламента R47, ред. 2"
        text = f"\t🛠 Перед проверкой см. {target}."

        for locator, address in (
            ("page:2", {"page": 2}),
            ("word/document.xml:p:4", {"part": "word/document.xml", "paragraph": 4}),
            ("line:3", {"line": 3}),
        ):
            with self.subTest(locator=locator):
                reference, = extract_references(edition, [Fragment(locator, address, text)])
                self.assertEqual(reference.kind, "cites")
                self.assertEqual(reference.target_namespace, "manual")
                self.assertEqual(reference.target_code, "R47")
                self.assertEqual(reference.target_edition_key, "2")
                self.assertEqual(reference.target_locator_key, "section:4.2")
                self.assertEqual(reference.fragment_locator, locator)
                self.assertEqual(reference.start_char, text.index(target))
                self.assertEqual(text[reference.start_char:reference.end_char], target)
                self.assertEqual(reference.target_literal, target)

    def test_easa_transitions_require_affirmative_source_wording(self):
        edition = Edition("EASA:AD", "2024-0053", "issue:original", None, None, {})
        text = (
            "EASA AD No.: 2024-0053\n"
            "Supersedure: This AD supersedes EASA AD 2022-0201 dated 26 September 2022.\n"
            "This AD does not supersede EASA AD 2020-0249R1.\n"
            "EASA AD 2025-0110 supersedes EASA AD 2023-0125.\n"
            "This AD retains the requirements of EASA AD 2022-0201, which is superseded.\n"
            "The TLD: ATR 72 Time Limits Document (TLD) Revision 22.\n"
            "Credit is given for ATR72 TLD at Revision 21.\n"
            "If this AD supersedes EASA AD 2019-0005, consult the issuer.\n"
            "SUPERSEDED"
        )
        refs = extract_references(edition, [Fragment("page:1", {"page": 1}, text)])
        self.assertEqual([(ref.kind, ref.target_code, ref.target_edition_key) for ref in refs], [
            ("supersedes", "2022-0201", None),
            ("cites", "2025-0110", None),
            ("cites", "2023-0125", None),
            ("cites", "2022-0201", None),
            ("cites", "ATR72-TLD", "22"),
            ("cites", "ATR72-TLD", "21"),
            ("cites", "2019-0005", None),
        ])
        self.assertEqual(refs[0].target_namespace, "EASA:AD")
        self.assertEqual(refs[0].target_literal, "EASA AD 2022-0201")
        self.assertEqual(text[refs[0].start_char:refs[0].end_char], "This AD supersedes EASA AD 2022-0201")
        self.assertEqual(refs[4].target_namespace, "ATR:TLD")

    def test_preserves_revision_syntax_without_inventing_original_issues(self):
        edition = Edition("EASA:AD", "2025-0223", "R2", None, None, {})
        text = (
            "Revision: This AD revises EASA AD 2025-0223 at original issue.\n"
            "This AD revises EASA AD 2025-\n0223R1.\n"
            "This AD revises EASA AD 2025-0223.\n"
            "See EASA AD 2025-0223R2."
        )
        refs = extract_references(edition, [Fragment("page:1", {"page": 1}, text)])
        self.assertEqual(
            [(ref.kind, ref.target_code, ref.target_edition_key) for ref in refs],
            [("revises", "2025-0223", "issue:original"), ("revises", "2025-0223", "R1"),
             ("revises", "2025-0223", None)],
        )
        self.assertEqual(refs[1].target_literal, "EASA AD 2025-\n0223R1")

    def test_only_binds_named_russian_targets_and_retains_unknown_basis(self):
        edition = Edition("manual", "R47", "3", None, None, {})
        text = (
            "Регламент R47.\n"
            "Настоящий регламент заменяет регламент R47, ред. 2.\n"
            "Взамен регламента R48, редакция 1.\n"
            "Настоящий регламент пересматривает документ R50, ред. 2.\n"
            "Не см. п. 4.2 регламента R49, ред. 1.\n"
            "См. п. 4.2 регламента R47, ред. 3.\n"
            "Основание: регламент R47, ред. 3.\n"
            "Основание: отсутствует.\n"
            "Основание: действующий документ о техническом обслуживании."
        )
        replaced, replacement, revised, unresolved = extract_references(
            edition, [Fragment("page:1", {"page": 1}, text)],
        )
        self.assertEqual(
            [(ref.kind, ref.target_code, ref.target_edition_key) for ref in (replaced, replacement, revised)],
            [("supersedes", "R47", "2"), ("supersedes", "R48", "1"), ("revises", "R50", "2")],
        )
        self.assertEqual(
            text[replaced.start_char:replaced.end_char], "Настоящий регламент заменяет регламент R47, ред. 2",
        )
        self.assertEqual(unresolved.kind, "cites")
        self.assertEqual(unresolved.target_literal, "действующий документ о техническом обслуживании.")
        self.assertIsNone(unresolved.target_namespace)
        self.assertIsNone(unresolved.target_code)

    def test_adjacent_fragment_does_not_claim_unquotable_transition(self):
        edition = Edition("manual", "I82", "1", None, None, {})
        first = Fragment("line:1", {"line": 1}, "This AD supersedes")
        second = Fragment("line:2", {"line": 2}, "EASA AD 2020-0173")
        ref, = extract_references(edition, [first, second])
        self.assertEqual(ref.kind, "cites")
        self.assertEqual(ref.fragment_locator, second.locator)
        self.assertEqual(second.text[ref.start_char:ref.end_char], ref.target_literal)

        first = Fragment("line:1", {"line": 1}, "Основание:")
        next_line = Fragment("line:2", {"line": 2}, "Утверждённая программа ТО")
        after_blank = Fragment("line:3", {"line": 3}, next_line.text)
        ref, = extract_references(edition, [first, next_line])
        self.assertEqual(ref.fragment_locator, next_line.locator)
        self.assertEqual(extract_references(edition, [first, after_blank]), ())

    def test_explicit_references_without_document_codes_remain_unresolved(self):
        edition = Edition("manual", "I82", "1", None, None, {})
        text = (
            "См. приложение Б. Действуйте согласно действующему регламенту.\n"
            "See Annex A. Do not see Annex B.\n"
            "См. п. 2 настоящего регламента. См. п. 3.\n"
            "Действующая инструкция принята."
        )
        refs = extract_references(edition, [Fragment("page:1", {"page": 1}, text)])
        self.assertEqual(
            [ref.target_literal for ref in refs], ["приложение Б", "действующему регламенту", "Annex A"],
        )
        for ref in refs:
            self.assertEqual(ref.kind, "cites")
            self.assertIsNone(ref.target_namespace)
            self.assertIsNone(ref.target_code)
            self.assertEqual(text[ref.start_char:ref.end_char], ref.target_literal)

    def test_lettered_standard_is_a_citation_with_exact_evidence(self):
        edition = Edition("manual", "I82", "1", None, None, {})
        text = (
            "Работы выполнять в соответствии со стандартом А.\n"
            "См. стандарт «B», ред. 2, п. 4.2.\n"
            "Проверка проходит не в соответствии со стандартом В."
        )
        basic, edition_and_section = extract_references(edition, [Fragment("page:1", {"page": 1}, text)])
        self.assertEqual((basic.kind, basic.target_namespace, basic.target_code), ("cites", "manual", "А"))
        self.assertEqual(basic.target_literal, "стандартом А")
        self.assertEqual(text[basic.start_char:basic.end_char], "в соответствии со стандартом А")
        self.assertEqual(
            (edition_and_section.kind, edition_and_section.target_code, edition_and_section.target_edition_key,
             edition_and_section.target_locator_key),
            ("cites", "B", "2", "section:4.2"),
        )
