from datetime import date
from io import BytesIO
import unittest
from unittest.mock import patch

from pypdf import PdfWriter

import ingestion.rosaviatsiya as rosaviatsiya
from ingestion.domain import Original


BASE = "https://favt.gov.ru"
INDEX_URL = (
    BASE + "/dejatelnost-podderzhanie-letnoj-godnosti-direktivy-letnoi-godnosti-rossyiskogo-proizvodstva/"
)
ANSAT_PATH = "/dejatelnost-podderzhanie-letnoj-godnosti-vertolety-ansat/"
IL96_PATH = "/dejatelnost-podderzhanie-letnoj-godnosti-samolety-il-96-300/"
CATALOG_URL = BASE + ANSAT_PATH
MATERIALS = "/public/materials/"
AS_OF = date(2026, 12, 5)


def catalog(*rows):
    return ("""<!doctype html><meta charset="utf-8"><div id="content-text"><table>
        <tbody><tr>
            <th>Дата издания</th><th>№ директивы</th>
            <th>Текст Директивы, Решения</th><th>Дополнительная информация</th>
        </tr>""" + "".join(rows) + "</tbody></table></div>").encode("utf-8")


def directive(number, links, note="", issued="08.08.2025"):
    return f"<tr><td>{issued}</td><td>{number}</td><td>{links}</td><td>{note}</td></tr>"


def pdf_link(filename, label="Текст директивы"):
    return f'<a href="{MATERIALS}{filename}">{label}</a>'


class RosaviatsiyaIndexTests(unittest.TestCase):
    def test_reads_type_urls_only_from_the_index_table(self):
        outside = "/dejatelnost-podderzhanie-letnoj-godnosti-vertolety-mi/"
        index = f"""<!doctype html><meta charset="utf-8">
            <table><tr><td>Вертолет:</td><td><a href="{outside}">МИ-8</a></td></tr></table>
            <div id="content-text">
                <p><a href="/instructions/">Пояснения</a></p>
                <table><tr><td></td><td>Тип*</td></tr>
                    <tr><td>Самолет:</td><td><a href="{BASE}{IL96_PATH}">ИЛ-96-300</a></td></tr>
                    <tr><td>Вертолет:</td><td><a href="..{ANSAT_PATH}">АНСАТ</a></td></tr>
                </table>
            </div>""".encode("utf-8")
        self.assertCountEqual(
            rosaviatsiya.catalog_urls(index, INDEX_URL), [BASE + IL96_PATH, CATALOG_URL],
        )

    def test_empty_or_malformed_index_raises_value_error(self):
        for data in (b"", b'<div id="content-text"><table></table></div>'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                list(rosaviatsiya.catalog_urls(data, INDEX_URL))


class RosaviatsiyaCatalogTests(unittest.TestCase):
    def test_nested_links_belong_to_parent_row_and_keep_distinct_pdfs(self):
        number = "2025-FATA-010144R-05"
        data = catalog(directive(number, f"""
            <table><tbody>
                <tr><td>{pdf_link("russian.pdf", "Директива RUS")}</td></tr>
                <tr><td>{pdf_link("english.PDF", "Директива ENG")}</td></tr>
                <tr><td>{pdf_link("technical.pdf", "Техническое решение")}</td></tr>
            </tbody></table>
        """))
        attachments = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF)
        self.assertCountEqual(
            [(item.number, item.label, item.url, item.issued_on) for item in attachments],
            [
                (number, "Директива RUS", BASE + MATERIALS + "russian.pdf", date(2025, 8, 8)),
                (number, "Директива ENG", BASE + MATERIALS + "english.PDF", date(2025, 8, 8)),
                (number, "Техническое решение", BASE + MATERIALS + "technical.pdf", date(2025, 8, 8)),
            ],
        )

    def test_same_url_retains_both_directive_numbers(self):
        first, second = "2025-FATA-010144R-05", "2026-FATA-010144R-01"
        data = catalog(
            directive(first, pdf_link("shared.pdf", "Материалы к первой директиве")),
            directive(second, pdf_link("shared.pdf", "Материалы ко второй директиве"), issued="23.03.2026"),
        )
        attachments = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF)
        url = BASE + MATERIALS + "shared.pdf"
        self.assertCountEqual(
            [(item.number, item.label, item.url, item.issued_on) for item in attachments],
            [
                (first, "Материалы к первой директиве", url, date(2025, 8, 8)),
                (second, "Материалы ко второй директиве", url, date(2026, 3, 23)),
            ],
        )

    def test_empty_note_leaves_status_and_effective_dates_unknown(self):
        data = catalog(directive("2025-FATA-010144R-05", pdf_link("directive.pdf"), note=" &nbsp; "))
        attachment, = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF)
        self.assertIsNone(attachment.status)
        self.assertIsNone(attachment.effective_from)
        self.assertIsNone(attachment.effective_until)

    def test_omits_explicitly_cancelled_and_replaced_directives(self):
        data = catalog(
            directive("2025-FATA-010144R-04", pdf_link("cancelled.pdf"), "Директива отменена"),
            directive(
                "2025-FATA-010144R-05", pdf_link("replaced.pdf"),
                "Заменена Директивой летной годности № 2026-FATA-010144R-01",
            ),
            directive("2026-FATA-010144R-01", pdf_link("current.pdf"), issued="23.03.2026"),
        )
        current, = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF)
        self.assertEqual(current.number, "2026-FATA-010144R-01")
        self.assertEqual(current.url, BASE + MATERIALS + "current.pdf")

    def test_cancellation_covers_repeated_number_even_with_an_empty_note_on_one_row(self):
        repeated = "2025-FATA-010144R-06"
        unmarked = directive(repeated, pdf_link("august-01.pdf"), issued="01.08.2025")
        cancelled = directive(
            repeated, pdf_link("august-08.pdf"),
            "Директива отменена Директивой ЛГ от 23.03.2026 № 2026-FATA-010144R-01",
        )
        replacement = directive("2026-FATA-010144R-01", pdf_link("march-23.pdf"), issued="23.03.2026")
        for rows in ((unmarked, cancelled), (cancelled, unmarked)):
            with self.subTest(rows=rows):
                current, = rosaviatsiya.attachments_in_catalog(catalog(*rows, replacement), CATALOG_URL, AS_OF)
                self.assertEqual(current.url, BASE + MATERIALS + "march-23.pdf")

    def test_termination_excludes_directive_starting_on_the_stated_day(self):
        number = "2025-FATA-010144R-05"
        data = catalog(
            directive(number, pdf_link("expires.pdf"), "Действие директивы прекращается с 31.01.2027"),
            directive(
                "2025-FATA-010144R-04", pdf_link("already-ended.pdf"),
                "Действие директивы прекращено с 01.11.2026",
            ),
            directive("2026-FATA-010144R-01", pdf_link("retained.pdf"), issued="23.03.2026"),
        )
        before = date(2027, 1, 30)
        attachments = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, before)
        self.assertCountEqual(
            [(item.number, item.effective_until) for item in attachments],
            [(number, date(2027, 1, 31)), ("2026-FATA-010144R-01", None)],
        )
        for as_of in (date(2027, 1, 31), date(2027, 2, 1)):
            with self.subTest(as_of=as_of):
                retained, = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, as_of)
                self.assertEqual(retained.number, "2026-FATA-010144R-01")

    def test_mi8_catalog_termination_note_excludes_directive_from_stated_date(self):
        number = "2026-МИ-8,171-05"
        page_url = BASE + "/dejatelnost-podderzhanie-letnoj-godnosti-vertolety-mi/"
        data = catalog(directive(
            number, pdf_link("mi8-05.pdf"),
            "Прекращает действие с 31.01.2027 на основании Директивы летной годности "
            "№ 2026-МИ-8,171-08 от 21.10.2026",
            issued="09.07.2026",
        ))
        for as_of, expected in (
            (date(2027, 1, 30), [(number, date(2027, 1, 31))]),
            (date(2027, 1, 31), []),
            (date(2027, 2, 1), []),
        ):
            with self.subTest(as_of=as_of):
                attachments = rosaviatsiya.attachments_in_catalog(data, page_url, as_of)
                self.assertEqual([(item.number, item.effective_until) for item in attachments], expected)

    def test_explicit_introduction_date_controls_inclusion(self):
        number = "2026-FATA-010144R-01"
        data = catalog(
            directive(number, pdf_link("future.pdf"), "Дата введения в действие: 01.02.2027", issued="23.03.2026"),
            directive("2025-FATA-010144R-05", pdf_link("retained.pdf")),
        )
        retained, = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, date(2027, 1, 31))
        self.assertEqual(retained.number, "2025-FATA-010144R-05")
        attachments = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, date(2027, 2, 1))
        self.assertCountEqual(
            [(item.number, item.effective_from) for item in attachments],
            [(number, date(2027, 2, 1)), ("2025-FATA-010144R-05", None)],
        )

    def test_applicability_change_keeps_directive_and_source_note(self):
        note = "Изменена применимость директивы с 01.11.2026"
        data = catalog(directive("2025-FATA-010144R-05", pdf_link("applicability.pdf"), note))
        attachment, = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF)
        self.assertEqual(attachment.note, note)
        self.assertEqual(attachment.url, BASE + MATERIALS + "applicability.pdf")
        self.assertIsNone(attachment.effective_until)

    def test_empty_or_broken_catalog_raises_value_error(self):
        wrong_scope = catalog(directive("2025-FATA-010144R-05", pdf_link("elsewhere.pdf")))
        invalid_catalogs = (
            b"",
            wrong_scope.replace(b"content-text", b"navigation"),
            catalog(),
            catalog(f'<tr><td>08.08.2025</td><td>{pdf_link("missing-columns.pdf")}</td></tr>'),
        )
        for data in invalid_catalogs:
            with self.subTest(data=data), self.assertRaises(ValueError):
                list(rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF))


class RosaviatsiyaSourceTests(unittest.TestCase):
    def test_publisher_host_is_required_for_type_pages_and_pdfs(self):
        for host in ("example.test", "favt.gov.ru@example.test", "favt.gov.ru.example.test"):
            type_url = f"https://{host}{ANSAT_PATH}"
            pdf_url = f"https://{host}{MATERIALS}directive.pdf"
            index = f"""<!doctype html><meta charset="utf-8"><div id="content-text"><table>
                <tr><td></td><td>Тип*</td></tr>
                <tr><td>Вертолет:</td><td><a href="{type_url}">АНСАТ</a></td></tr>
                </table></div>""".encode("utf-8")
            data = catalog(directive("2025-FATA-010144R-05", f'<a href="{pdf_url}">Директива</a>'))
            with self.subTest(host=host, source="index"), self.assertRaises(ValueError):
                list(rosaviatsiya.catalog_urls(index, INDEX_URL))
            with self.subTest(host=host, source="catalog"), self.assertRaises(ValueError):
                list(rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF))

    def test_fetch_attachment_keeps_publisher_requisites_and_original_pdf(self):
        number = "2025-FATA-010144R-05"
        label = "ДЛГ 2025-FATA-010144R-05 RUS"
        data = catalog(directive(number, pdf_link("directive.PDF", label)))
        attachment, = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF)
        stream = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.write(stream)
        pdf = stream.getvalue()
        file_url = BASE + MATERIALS + "directive.PDF"

        with patch("ingestion.rosaviatsiya.download", return_value=(file_url, pdf)) as download:
            document = rosaviatsiya.fetch_attachment(None, attachment, CATALOG_URL)

        download.assert_called_once()
        self.assertEqual(download.call_args.args[1], file_url)
        self.assertEqual(document.source, "rosaviatsiya")
        self.assertEqual(document.number, number)
        self.assertEqual(document.title, label)
        self.assertEqual(document.card_url, CATALOG_URL)
        self.assertEqual(document.file_url, file_url)
        self.assertEqual(document.filename, "directive.PDF")
        self.assertEqual(document.file, Original(pdf))

    def test_fetch_attachment_rejects_truncated_pdf(self):
        data = catalog(directive("2025-FATA-010144R-05", pdf_link("truncated.pdf")))
        attachment, = rosaviatsiya.attachments_in_catalog(data, CATALOG_URL, AS_OF)
        with patch("ingestion.rosaviatsiya.download", return_value=(attachment.url, b"%PDF-1.7\ntruncated")):
            with self.assertRaises(ValueError):
                rosaviatsiya.fetch_attachment(None, attachment, CATALOG_URL)
