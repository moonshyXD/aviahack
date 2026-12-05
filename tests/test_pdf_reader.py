"""Page provenance, OCR failures and repeated printed numbers in physical PDFs."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from agent.__main__ import snapshot_records
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.document_input import document_record
from agent.easa import easa_record
from agent.usecases import Analyzer
from agent.pdf_reader import read_pages
from service.agent_cli import LocalAgent
from service.domain import Source


def text_page(writer, lines):
    page = writer.add_blank_page(width=500, height=650)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    contents = DecodedStreamObject()
    commands = ["BT /F1 14 Tf 40 565 Td 23 TL"]
    for line in lines:
        commands.extend([f"({line}) Tj", "T*"])
    contents.set_data((" ".join(commands) + " ET").encode("ascii"))
    page.replace_contents(contents)
    return page


class PdfReading(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "document.pdf"

    def test_repeated_numbers_have_distinct_page_addresses(self):
        writer = PdfWriter()
        text_page(writer, ["1. First inspection.", "1. Second inspection."])
        text_page(writer, ["1. Appendix inspection.", "2. Next item."])
        writer.write(self.path)
        with patch("agent.pdf_reader.recognize_page", side_effect=AssertionError):
            record, warnings = document_record(self.path)
        self.assertEqual(warnings, [])
        self.assertEqual([(r["section_id"], r["physical_page"], r["text"]) for r in record["sections"]],
                         [("page-1-b1", 1, "First inspection."), ("page-1-b2", 1, "Second inspection."),
                          ("page-2-b1", 2, "Appendix inspection."), ("2", 2, "Next item.")])

    def test_missing_ocr_preserves_other_pages_and_explains_loss(self):
        writer = PdfWriter()
        text_page(writer, ["2. Readable inspection."])
        writer.add_blank_page(width=500, height=650)
        writer.write(self.path)
        with patch("agent.pdf_reader.recognize_page", side_effect=FileNotFoundError):
            record, warnings = document_record(self.path)
            blank, = read_pages(self.path, 2)
        self.assertEqual(record["sections"][0]["physical_page"], 1)
        self.assertIn("стр. 2", warnings[0])
        self.assertIn("недоступно", blank.issue)
        self.assertEqual(blank.text, "")

    def test_uncertain_reference_target_requires_original(self):
        target = self.path.with_name("I.txt")
        target.write_text("Инструкция I94\n5.2. См. пункт 9.9 регламента R62.")
        basis = self.path.with_name("R.txt")
        basis.write_text("Регламент R62\n9.9. Объект Сосна. Интервал контроля: 7 месяцев.")
        records = [document_record(path)[0] for path in (target, basis)]
        engine = Analyzer(read_knowledge(Path("docs/agent")), GrammarExtractor(), ScopeSearch)
        def check():
            source = snapshot_records(records, [], "2026-12-05")
            finding, = engine.analyze(source).findings()
            return finding
        self.assertEqual(check().verdict, "compatible")
        row, = records[1]["sections"]
        row.update(role="pdf_uncertain", read_issue="Неуверенное распознавание числа.", physical_page=2)
        finding = check()
        self.assertEqual((finding.verdict, finding.confidence), ("needs_expert", "low"))
        self.assertIn("распознавание", finding.reason)
        self.assertFalse(finding.proposal)

    def test_easa_repeats_keep_both_physical_pages(self):
        header = "EASA AD No.: 2000-9999R3\n"
        pages = [header + "Page 1 of 2\nEffective Date: Revision 3: 15 December 2025\n(1) First item.",
                 header + "Page 2 of 2\n(1) Second item.\n(1) Third item."]
        record = easa_record("\n".join(pages), self.path.name, physical_pages=pages)
        rows = [r for r in record["sections"] if "item." in r["text"]]
        self.assertEqual([(r["section_id"], r["physical_page"]) for r in rows],
                         [("page-1-p1", 1), ("page-2-p1", 2), ("page-2-p1-b2", 2)])
        self.assertTrue(all(r["read_issue"] for r in rows))

    def test_password_has_specific_error(self):
        writer = PdfWriter()
        text_page(writer, ["1. Sealed."])
        writer.encrypt("sample")
        writer.write(self.path)
        with self.assertRaisesRegex(ValueError, "пароль"):
            read_pages(self.path)

    @unittest.skipUnless(shutil.which("pdftoppm") and shutil.which("tesseract"), "requires installed OCR tools")
    def test_image_and_native_pages_agree_with_chat(self):
        original = self.path.with_name("source.pdf")
        writer = PdfWriter()
        text_page(writer, ["1. Inspect hydraulic pump.", "Document number 4285."])
        writer.write(original)
        raster = subprocess.run(["pdftoppm", "-gray", "-singlefile", "-scale-to", "1300", str(original)],
                                check=True, capture_output=True).stdout
        header = re.match(rb"P5\s+(\d+)\s+(\d+)\s+255\s", raster)
        self.assertIsNotNone(header)
        image = DecodedStreamObject()
        image.set_data(raster[header.end():])
        image.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                      NameObject("/Width"): NumberObject(int(header[1])), NameObject("/Height"): NumberObject(int(header[2])),
                      NameObject("/ColorSpace"): NameObject("/DeviceGray"), NameObject("/BitsPerComponent"): NumberObject(8)})
        writer = PdfWriter()
        text_page(writer, ["1. Digital reference."])
        scan = writer.add_blank_page(width=500, height=650)
        scan[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/Scan"): writer._add_object(image.flate_encode())})})
        draw = DecodedStreamObject()
        draw.set_data(b"q 500 0 0 650 0 0 cm /Scan Do Q")
        scan.replace_contents(draw)
        writer.write(self.path)
        record, _ = document_record(self.path)
        self.assertEqual([r["physical_page"] for r in record["sections"]], [1, 2])
        source = Source(self.path.name, self.path.read_bytes())
        excerpt = LocalAgent(Path(".")).excerpt(source, 2)
        self.assertEqual((excerpt["page"], excerpt["method"], excerpt["sha256"]), (2, "ocr", source.digest))
        self.assertIn("4285", excerpt["text"])
        self.assertIn(record["sections"][1]["text"], excerpt["text"])

        overlay = PdfWriter()
        header = text_page(overlay, ["Administrative copy of the original record supplied for identification.",
                                     "This letterhead is selectable but the inspection and its number are in the scanned image."])
        scan.merge_transformed_page(header, Transformation().translate(0, -460))
        writer.write(self.path)
        reading, = read_pages(self.path, 2)
        self.assertEqual(reading.method, "ocr")
        self.assertIn("4285", reading.text)

        # The same drawing can be wrapped in reusable forms by a PDF producer.
        for _ in range(2):
            form = DecodedStreamObject()
            form.set_data(scan.get_contents().get_data())
            form.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                         NameObject("/BBox"): scan.cropbox, NameObject("/Resources"): scan["/Resources"]})
            scan[NameObject("/Resources")] = DictionaryObject({
                NameObject("/XObject"): DictionaryObject({NameObject("/Wrapped"): writer._add_object(form)})})
            draw = DecodedStreamObject()
            draw.set_data(b"q /Wrapped Do Q")
            scan.replace_contents(draw)
        writer.write(self.path)
        nested, = read_pages(self.path, 2)
        self.assertEqual((nested.method, nested.text), (reading.method, reading.text))

        outside = PdfWriter()
        extra = text_page(outside, ["Interval 9999 months."])
        scan.merge_transformed_page(extra, Transformation().translate(0, -460))
        scan.cropbox.lower_left = (0, 450)
        writer.write(self.path)
        self.assertIn("9999", PdfReader(self.path).pages[1].extract_text())
        cropped, = read_pages(self.path, 2)
        self.assertIn("4285", cropped.text)
        self.assertNotIn("9999", cropped.text)
        with patch("agent.pdf_reader.recognize_page", side_effect=FileNotFoundError):
            failed, = read_pages(self.path, 2)
        self.assertEqual((failed.method, failed.text), ("partial", ""))
