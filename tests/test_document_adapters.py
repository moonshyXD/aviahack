import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from agent.adapters import GrammarExtractor, LocalSnapshot, read_knowledge
from agent.document_input import document_record, read_docx

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = read_knowledge(ROOT / "docs" / "agent")


class DocumentAdaptersTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, name, text):
        path = self.root / name
        path.write_bytes(text.encode("utf-8"))
        return path

    def claims(self, text):
        record, warnings = document_record(self.write("source.txt", text))
        self.assertEqual(warnings, [])
        source = LocalSnapshot(record, natural=True)
        return {entry.address.section_id: GrammarExtractor().extract(source.read(entry.address), KNOWLEDGE)
                for entry in source.manifest()}

    def cli(self, *args):
        process = subprocess.run([sys.executable, "-m", "agent", *map(str, args)],
                                 cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_markdown_and_text_with_same_stem_keep_source_citations(self):
        basis = self.write("проверка.txt", "Регламент РТ-13\nОбъект: упор\n1) Толщина не менее 8 мм.")
        instruction = self.root / "проверка.MD"
        body = "# Инструкция ИН-17\r\nОбъект: упор\r\n1) Толщина 2 мм согласно регламенту РТ-13."
        instruction.write_bytes(body.encode("cp1251"))
        finding, = self.cli("analyze", self.root)["findings"]
        self.assertEqual(finding["verdict"], "conflict")
        sources = {basis.name: basis.read_text(), instruction.name: body}
        self.assertEqual({e["source_file"] for e in finding["evidence"]}, set(sources))
        for evidence in finding["evidence"]:
            self.assertIn(evidence["quote"], sources[evidence["source_file"]])

    def test_markdown_list_keeps_repeated_numbers_and_literal_text(self):
        md = self.write("заметки.md", "# Заметки\n1. **первый**\n1. Второй [пункт](место)")
        txt = self.write("заметки.txt", "Текст без номера")
        record, warnings = document_record(md)
        self.assertEqual(warnings, [])
        self.assertNotEqual(record["doc_id"], document_record(txt)[0]["doc_id"])
        sections = record["sections"]
        self.assertEqual(len(sections), len({row["section_id"] for row in sections}))
        self.assertEqual([row["text"] for row in sections], ["# Заметки", "**первый**", "Второй [пункт](место)"])

    def test_metadata_and_exact_multiline_quote(self):
        statement = "Зазор насоса Н-07 не должен\r\nпревышать 0,15 см согласно регламенту РТ-13 (ред. 3)."
        claims = self.claims("Инструкция И-98\r\nРедакция: 2\r\n2.7. " + statement)
        c = claims["2.7"]
        self.assertEqual((c.kind, c.parameter, c.amount, c.unit, c.operator),
                         ("instruction", "зазор", "0.15", "cm", "le"))
        self.assertEqual((c.object_id, c.references, c.reference_version, c.quote),
                         ("н-07", ("РТ-13",), "3", statement))
        self.assertEqual((claims["@edition"].kind, claims["@edition"].quote), ("edition", "Редакция: 2"))

    def test_modal_term_and_unrecognized_compound(self):
        claims = self.claims("Стандарт СТ-12\nОбъект: кассета\n"
                             "1. Допускается отключать привод.\n"
                             "2. Термин «люфт» означает свободный ход.\n"
                             "3. Толщина от 3 до 6 мм.\n4. Толщина около 7 мм.")
        self.assertEqual((claims["1"].parameter, claims["1"].amount, claims["1"].priority),
                         ("modality:отключать привод", "may", 2))
        self.assertEqual((claims["2"].parameter, claims["2"].amount), ("term:люфт", "свободный ход"))
        self.assertEqual((claims["3"].kind, claims["4"].kind), ("unknown", "unknown"))

    def test_heading_object_and_missing_reference(self):
        c = self.claims("Инструкция по проверке насоса Н-23\n1) Контроль проводить не реже одного раза в 18 месяцев.")["1"]
        self.assertEqual((c.kind, c.object_id, c.parameter, c.operator, c.references),
                         ("instruction", "н-23", "interval", "le", ()))

    def test_docx_table_and_split_runs(self):
        file = self.root / "table.docx"
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        with ZipFile(file, "w") as archive:
            archive.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body>'
                             '<w:p><w:r><w:t>Регламент Р-53</w:t></w:r></w:p>'
                             '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>7.5</w:t></w:r></w:p></w:tc>'
                             '<w:tc><w:p><w:r><w:t>Диаметр </w:t></w:r><w:r><w:t>насоса 25 мм.</w:t>'
                             '</w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
        self.assertIn("Диаметр насоса 25 мм.", read_docx(file))
        row = document_record(file)[0]["sections"][0]
        self.assertEqual((row["doc_id"], row["section_id"], row["text"]),
                         ("Р-53", "7.5", "Диаметр насоса 25 мм."))
        report = self.cli("analyze", file)
        self.assertEqual(report["coverage"]["total_sections"], 1)
        self.assertIsNotNone(report["coverage"]["empty_reason"])

    def test_same_section_number_in_five_files_and_revision(self):
        self.write("basis.txt", "Регламент РТ-13\nРедакция 3\nОбъект: упор\n1) Толщина не менее 8 мм.")
        for code in ("ИН-17", "ИН-18"):
            self.write(code + ".txt", f"Инструкция {code}\nОбъект: упор\n1) Толщина 2 мм согласно регламенту РТ-13.")
        self.write("overview.txt", "Пояснительная записка\n1) Состав группы уточняется.")
        self.write("notes.txt", "Регламент РТ-14\n1) Описание оснастки.")
        run = self.cli("analyze", self.root)
        expected = {quote(doc, safe="") + "/1" for doc in ("ИН-17", "ИН-18")}
        self.assertEqual({f["case_id"] for f in run["findings"]}, expected)
        for f in run["findings"]:
            self.assertEqual(f["verdict"], "conflict")
            for evidence in f["evidence"]:
                self.assertIn(evidence["quote"], (self.root / evidence["source_file"]).read_text())
        self.assertTrue(any(x["source_file"] == "notes.txt" for x in run["coverage"]["unprocessed"]))
        revised = self.cli("revisions", self.root, self.root, "--verify-full")
        self.assertTrue(revised["equivalent"])
        self.assertFalse(revised["alerts"])

    def test_encodings_and_file_errors_are_isolated(self):
        for encoding, name, code in (("cp1251", "first.txt", "ИН-17"), ("utf-16", "second.txt", "ИН-18")):
            (self.root / name).write_bytes(f"Инструкция {code}\nОбъект: кассета\n1. Толщина 4 мм.".encode(encoding))
        (self.root / "damaged.txt").write_bytes(b"\x00\x01\x02bad")
        (self.root / "broken.docx").write_bytes(b"damaged")
        run = self.cli("analyze", self.root)
        self.assertEqual(len(run["findings"]), 2)
        for file in ("damaged.txt", "broken.docx"):
            self.assertTrue(any(file in warning for warning in run["warnings"]))
        self.assertTrue(any("Windows-1251" in warning for warning in run["warnings"]))

    def test_date_selection_and_reference_version(self):
        for version, start in (("1", "2024-01-01"), ("2", "2025-01-01")):
            self.write(f"standard-{version}.txt",
                       f"Регламент Р-27\nРедакция {version}\nДействует с {start}\n1. Толщина насоса 2 мм.")
        self.write("instruction.txt", "Инструкция И-07\n1. Применять регламент Р-27 в редакции 1.")
        run = self.cli("revisions", self.root, self.root, "--old-date", "2024-12-31",
                       "--new-date", "2025-01-01", "--verify-full")
        self.assertTrue(run["equivalent"])
        self.assertEqual(run["findings"][0]["verdict"], "conflict")
        self.assertEqual(run["findings"][0]["evidence"][1]["quote"], "Редакция 2")
        self.assertTrue(run["alerts"])

    def test_table_context_has_original_quote(self):
        self.write("basis.txt", "Регламент Р-3\nОбъект: кассета\n1) Масса не более 3 кг.")
        self.write("rows.txt", "Инструкция И-5\ncreated_for_testing: true\n"
                   "| Пункт | Объект | Масса, г | Основание |\n|---|---|---|---|\n"
                   "| 4.1 | кассета | 3500 г | регламент Р-3 |\n"
                   "| 4.2 | кассета | 3000 | регламент Р-3 |")
        report = self.cli("analyze", self.root)
        results = {f["evidence"][0]["section_id"]: f for f in report["findings"]}
        self.assertEqual({key: f["verdict"] for key, f in results.items()}, {"4.1": "conflict", "4.2": "compatible"})
        self.assertEqual(results["4.1"]["evidence"][0]["quote"], "| 4.1 | кассета | 3500 г | регламент Р-3 |")
        self.assertFalse(report["coverage"]["unprocessed"])

    def test_reference_and_short_frequency_clause(self):
        basis = self.claims("Регламент P31\nОбъект: устройство\n3. Не реже одного раза в 7 месяцев.")
        self.assertEqual((basis["3"].kind, basis["3"].amount, basis["3"].operator), ("general", "7", "le"))
        claims = self.claims("Инструкция A24\n1. Объект X. Исполнение Б. Интервал контроля: 7 месяцев. "
                             "Основание: регламент P31. См. пункт 3.2.\n2. См. пункт 3.2 регламента P31.")
        self.assertEqual((claims["1"].references, claims["1"].reference_section), (("P31",), "3.2"))
        self.assertEqual((claims["2"].parameter, claims["2"].reference_section), ("revision", "3.2"))

    def test_variant_designation_and_unreadable_nameplate(self):
        for token in ("А", "Б", "В", "С"):
            with self.subTest(token=token):
                claim = self.claims(f"Инструкция I11\n1. Объект Щит. Для исполнения {token} масса 10 г.")["1"]
                self.assertEqual(claim.variant, token.casefold())
        claim = self.claims("Инструкция I11\n1. Объект Щит. Масса 10 г. Буква исполнения на табличке стёрлась.")["1"]
        self.assertEqual(claim.variant, "")

    def test_uncertain_sources_and_revisions(self):
        instruction = "Инструкция I11\nОбъект: кассета\nОснование: регламент R21 и регламент R22\n1. Масса 10 г."
        first = "Регламент R21\nОбъект: кассета\n1. Масса 10 г."
        clauses = ("Если крышка закрыта, масса 20 г.", "Масса 20 г, если крышка закрыта.",
                   "Масса установлена в закрытой таблице.", "Масса 10 г.")
        previous = None
        for index, clause in enumerate(clauses):
            folder = self.root / str(index)
            folder.mkdir()
            (folder / "I.txt").write_text(instruction)
            (folder / "A.txt").write_text(first)
            (folder / "B.txt").write_text("Регламент R22\nОбъект: кассета\n1. " + clause)
            if previous is None:
                report = self.cli("analyze", folder)
            else:
                report = self.cli("revisions", previous, folder, "--verify-full")
                self.assertTrue(report["equivalent"])
            finding, = report["findings"]
            proven = index == len(clauses) - 1
            self.assertEqual(finding["verdict"], "compatible" if proven else "needs_expert")
            self.assertEqual(finding["expert_review"]["score"], 0 if proven else .70)
            self.assertEqual(bool(finding["expert_review"]["question"]), not proven)
            self.assertIn(clause, [e["quote"] for e in finding["evidence"]])
            if proven:
                self.assertEqual([a["case_id"] for a in report["alerts"]], ["I11/1"])
            previous = folder

    def test_equal_lengths_are_not_evidence_for_different_parts(self):
        source = "Регламент R47\n1.5. Объект Рама. В документах склада «вкладыш» и «ложемент» обозначают {}. Длина вкладыша составляет 40 мм.{}"
        self.write("instruction.txt", "Инструкция I82\n2.4. Объект Рама. Установите ложемент длиной 4 см согласно регламенту R47.")
        for relation, suffix, expected in (("одну и ту же деталь", "", "compatible"),
                                          ("разные детали", " Размер ложемента устанавливают отдельно.", "needs_expert")):
            with self.subTest(relation=relation):
                self.write("basis.txt", source.format(relation, suffix))
                finding, = self.cli("analyze", self.root)["findings"]
                self.assertEqual((finding["case_id"], finding["verdict"]), ("I82/2.4", expected))

    def test_unknown_model_with_a_linked_model_specific_exception(self):
        self.write("basis.txt", "Регламент R29\n1.2. Объект Шкаф. Для всех моделей интервал контроля: 11 месяцев. Исключения: приложение P61.")
        self.write("exception.txt", "Приложение P61 к регламенту R29\n1.6. Объект Шкаф. Только у модели Волна для исполнения Н интервал контроля: 18 месяцев.")
        self.write("instruction.txt", "Инструкция I67\n3.5. Объект Шкаф. Исполнение Н. Интервал контроля: 18 месяцев. Основание: регламент R29.")
        finding, = self.cli("analyze", self.root)["findings"]
        self.assertEqual(finding["verdict"], "needs_expert")
        self.assertIn("модель", finding["reason"])
        self.assertEqual({e["doc_id"] for e in finding["evidence"]}, {"I67", "R29", "P61"})

    def test_retained_section_and_active_edition_have_separate_source_files(self):
        from agent.__main__ import snapshot
        from agent.domain import Address, Claim
        from service.candidates import IndexedCandidates
        from unittest.mock import Mock

        suite = ROOT / "evals/arena_rules/holdout/amendment"
        source = snapshot(suite, "2028-09-01")
        section = source.read(Address("P44", "4.2")).entry
        active = source.read(Address("P44", "@edition")).entry
        self.assertEqual(source.documents["P44"]["source_file"], active.source_file)
        self.assertNotEqual(section.source_file, active.source_file)
        hit = dict(doc_id="P44", section_id="4.2", source_file=section.source_file)
        search = Mock()
        search.search.return_value = [dict(hit, version="2")]
        candidates = IndexedCandidates(search, None, source)
        self.assertEqual(candidates.search(Claim("instruction", object_id="каскад")), ())
        search.search.return_value = [dict(hit, version="1")]
        self.assertEqual(candidates.search(Claim("instruction", object_id="каскад")), (section.address,))

    def test_calendar_parameters_must_match_by_meaning(self):
        for basis, target, verdict in (
            ("Срок хранения", "Интервал контроля", "needs_expert"),
            ("Срок хранения", "Срок годности", "needs_expert"),
            ("Гарантийный срок", "Срок хранения", "needs_expert"),
            ("Срок хранения", "Период хранения", "conflict"),
            ("Срок годности", "Срок годности", "conflict"),
        ):
            with self.subTest(basis=basis, target=target):
                self.write("basis.txt", f"Регламент R55\n1. Объект Кассета. {basis} составляет 12 месяцев.")
                self.write("target.txt", f"Инструкция I55\n2. Объект Кассета. {target} составляет 24 месяца согласно регламенту R55.")
                f, = self.cli("analyze", self.root)["findings"]
                self.assertEqual((f["verdict"], f["type"]), (verdict, "dates"))
                self.assertEqual({e["doc_id"] for e in f["evidence"]}, {"I55", "R55"})
                if verdict == "needs_expert":
                    self.assertIsNone(f["proposal"])
                    self.assertIn("другой параметр", f["reason"])

    def test_cancel_list_and_superseded_amendment_base(self):
        import shutil
        source = ROOT / "evals/arena_rules/holdout/amendment"
        shutil.copytree(source, self.root, dirs_exist_ok=True)
        amendment = self.root / "dopolnenie.txt"
        text = amendment.read_text()
        original = "отменить пункт 4.1, сохранить пункт 4.2"
        for command in ("отменить пункт 4.1 и пункт 4.2", "исключить пункты 4.1, 4.2"):
            amendment.write_text(text.replace(original, command))
            run = self.cli("analyze", self.root, "--analysis-date", "2028-09-02")
            c = next(f for f in run["findings"] if f["case_id"] == "I56/7.5")
            self.assertEqual(c["verdict"], "conflict")
            self.assertFalse(any(e["section_id"] == "4.2" and e["doc_id"] == "P44" for e in c["evidence"]))
        amendment.write_text(text.replace("version: 2", "version: 3").replace("Редакция 2", "Редакция 3"))
        self.write("intermediate.txt", "doc_id: P44\nversion: 2\neffective_from: 2028-01-01\nПриложение P44\n"
                   "Полностью заменяет редакцию 1.\n4.9. Объект Каскад. Для исполнения М интервал контроля: 10 месяцев.")
        run = self.cli("analyze", self.root, "--analysis-date", "2028-09-02")
        c = next(f for f in run["findings"] if f["case_id"] == "I56/7.5")
        self.assertEqual(c["verdict"], "needs_expert")
        self.assertTrue(any("непрерывность" in w for w in run["warnings"]))

    def test_new_target_section_invalidates_an_existing_reference(self):
        before, after = self.root / "before", self.root / "after"
        before.mkdir(); after.mkdir()
        for folder in (before, after):
            (folder / "I.txt").write_text("Инструкция I94\n5.2. См. пункт 9.9 регламента R62.")
            text = "Регламент R62\n1.6. Объект Сосна. Интервал контроля: 7 месяцев."
            if folder == after:
                text += "\n9.9. Объект Сосна. Интервал контроля: 8 месяцев."
            (folder / "R.txt").write_text(text)
        r = self.cli("revisions", before, after, "--verify-full")
        self.assertTrue(r["equivalent"])
        self.assertEqual(r["findings"][0]["verdict"], "compatible")
        self.assertEqual([a["case_id"] for a in r["alerts"]], ["I94/5.2"])

    def test_version_pinned_by_a_regulation_invalidates_instructions(self):
        import shutil
        before = self.root / "before"
        shutil.copytree(ROOT / "evals/arena_rules/holdout/amendment", before)
        (before / "dopolnenie.txt").unlink()
        base = before / "osnova.txt"
        base.write_text(base.read_text().replace("приложение P44.", "приложение P44 редакции 1."))
        after = self.root / "after"
        shutil.copytree(before, after)
        appendix = after / "vypusk.txt"
        appendix.write_text(appendix.read_text().replace("version: 1", "version: 2"))
        r = self.cli("revisions", before, after, "--old-date", "2028-08-31", "--new-date", "2028-08-31",
                     "--verify-full")
        self.assertTrue(r["equivalent"])
        self.assertEqual(len(r["alerts"]), 4)
        self.assertTrue(all(f["verdict"] == "needs_expert" for f in r["findings"]))

    def test_targeted_exceptions_and_transitive_revision(self):
        import shutil
        from service.domain import preview_cards
        initial = self.root / "old"
        shutil.copytree(ROOT / "evals/arena_rules/holdout/amendment", initial)
        (initial / "dopolnenie.txt").unlink()
        base = initial / "osnova.txt"
        general = base.read_text()
        base.write_text(general.replace("приложение P44.", "см. пункт 4.1 приложения P44."))
        day = "2028-01-02"
        run = self.cli("analyze", initial, "--analysis-date", day)
        case = next(f for f in run["findings"] if f["case_id"] == "I56/7.5")
        self.assertEqual(case["verdict"], "conflict")
        self.assertFalse(any(e["section_id"] == "4.2" for e in case["evidence"]))
        base.write_text(general)
        outer = initial / "vypusk.txt"
        outer.write_text(outer.read_text().replace("16 месяцев.", "16 месяцев. Исключения: приложение Q55."))
        child = "Приложение Q55\n5.1. Объект Каскад. Для исполнения М интервал контроля: 16 месяцев."
        (initial / "child.txt").write_text(child)
        after = self.root / "new"
        shutil.copytree(initial, after)
        (after / "child.txt").write_text(child.replace("16 месяцев", "18 месяцев"))
        old = self.cli("analyze", initial, "--analysis-date", day)
        changed = self.cli("revisions", initial, after, "--old-date", day, "--new-date", day, "--verify-full")
        self.assertTrue(changed["equivalent"])
        self.assertIn("Q55", changed["dependencies"]["I56/7.5"])
        c = next(f for f in changed["findings"] if f["case_id"] == "I56/7.5")
        self.assertEqual((c["verdict"], c["recommended_months"]), ("conflict", 18))
        self.assertEqual({e["doc_id"] for e in c["evidence"]}, {"I56", "P44", "Q55", "R86"})
        self.assertEqual([x["case_id"] for x in changed["alerts"]], ["I56/7.5"])
        self.assertEqual([x["case_id"] for x in preview_cards(old, changed, {"child.txt"}, {"Q55"})], ["I56/7.5"])
        (after / "child.txt").write_text(child + " Исключения: приложение P44.")
        cycle = self.cli("analyze", after, "--analysis-date", day)
        c = next(f for f in cycle["findings"] if f["case_id"] == "I56/7.5")
        self.assertEqual(c["verdict"], "needs_expert")
        self.assertIn("цикл", c["reason"])

    def test_pdf_with_actual_text_layer(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        path = self.root / "handbook.pdf"
        writer = PdfWriter()
        page = writer.add_blank_page(400, 180)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 14 Tf 12 132 Td (4.2. Inspect coupling.) Tj ET")
        page.replace_contents(stream)
        writer.write(path)
        row = document_record(path)[0]["sections"][0]
        self.assertEqual((row["section_id"], row["text"]), ("4.2", "Inspect coupling."))
        run = self.cli("analyze", path)
        self.assertEqual(run["coverage"]["unprocessed"][0]["source_file"], path.name)
        self.assertIsNotNone(run["coverage"]["empty_reason"])


if __name__ == "__main__":
    unittest.main()
