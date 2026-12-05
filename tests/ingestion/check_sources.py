from contextlib import redirect_stderr
from io import BytesIO, StringIO
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from threading import Thread
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pypdf import PdfWriter

from ingestion import easa
from ingestion.airflow_health import COMPONENTS, main as health_status
from ingestion.domain import Original
from ingestion.files import manual_original


class SourceChecks(unittest.TestCase):
    def test_healthcheck_rejects_an_unhealthy_scheduler_with_http_200(self):
        report = {name: {"status": "healthy"} for name in COMPONENTS}

        class HealthResponse(BaseHTTPRequestHandler):
            def do_GET(self):
                payload = json.dumps(report).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), HealthResponse) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/v2/monitor/health"
                self.assertEqual(health_status(url), 0)
                report["scheduler"]["status"] = "unhealthy"
                diagnostic = StringIO()
                with redirect_stderr(diagnostic):
                    self.assertEqual(health_status(url), 1)
                self.assertIn("scheduler", diagnostic.getvalue())
            finally:
                server.shutdown()
                worker.join()

    def test_docx_fragment_locator_and_word_separators(self):
        from ingestion.fragments import document_fragments
        package = BytesIO()
        xml = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                 <w:body><w:p/><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Left</w:t><w:tab/><w:t>right</w:t>
                 <w:br/><w:t>next</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"""
        with ZipFile(package, "w") as archive:
            archive.writestr("word/document.xml", xml)
        _, fragments = document_fragments(Original(package.getvalue()))
        self.assertEqual(len(fragments), 1)
        self.assertEqual(fragments[0].address, {"part": "word/document.xml", "paragraph": 2})
        self.assertEqual(fragments[0].text, "Left\tright\nnext")

    def test_selects_directive_instead_of_appendix_or_draft(self):
        number = "2024-0044-E"
        card_url = f"{easa.BASE}/ad/{number}"
        prefix = f"{easa.BASE}/blob/"
        main = prefix + "EASA_AD_2024_0044_E.pdf/EAD_2024-0044-E_1"
        card = f"""
            <div id="toolbar-title"><h2>{number}: Official subject</h2></div>
            <table class="table-detail"><tr><td>Number</td><td>{number}</td></tr></table>
            <a href="{prefix}EASA_AD_2024_0044_E_Appendix.pdf/EAD_2024-0044-E_2">Annex</a>
            <a href="{prefix}EASA_PAD_24_010.zip/EAD_2024-0044-E_3">Draft</a>
            <a href="{main}">Final directive</a>
        """.encode()
        self.assertEqual(easa.card_details(card, card_url, number), ("Official subject", main, "EASA_AD_2024_0044_E.pdf"))
        with self.assertRaises(ValueError):
            easa.card_details(card, card_url, "2024-0045-E")
        for invalid in ("https://example.test/other.pdf", "https://ad.easa.europa.eu@example.test/other.pdf"):
            with self.assertRaises(ValueError):
                easa.publisher_url(invalid)

    def test_catalog_filters_authority_and_aircraft_and_keeps_page_origin(self):
        rows = []
        for number, aircraft in (("2024-0001", "ATR 72-600"), ("US-2024-11-02", "ATR 72"), ("2024-0002", "ATR 42")):
            rows.append(f'<tr><td><a class="easa_cd" href="/ad/{number}">{number}</a></td><td><li class="model">{aircraft}</li></td></tr>')
        html = ("<!doctype html><table class='ad-list'>" + "".join(rows) + "</table>").encode()
        with patch("ingestion.easa.download", side_effect=lambda session, url, limit: (url, html)):
            snapshot, numbers = easa.fetch_catalog(None, 2)
        self.assertEqual(numbers, ["2024-0001"])
        self.assertIn("page-2/", snapshot.file_url)
        self.assertEqual(snapshot.file.data, html)

    def test_original_key_depends_only_on_bytes_and_docx_is_preserved(self):
        html = b"<!doctype html><p>archived</p>"
        self.assertEqual(manual_original(html, "txt").key, Original(html).key)
        stream = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.write(stream)
        pdf = stream.getvalue()
        self.assertEqual(manual_original(pdf, "pdf").data, pdf)
        self.assertTrue(Original(pdf).key.endswith(".pdf"))
        package = BytesIO()
        with ZipFile(package, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("word/document.xml", "<document/>")
        docx = manual_original(package.getvalue(), "docx")
        self.assertEqual(docx.data, package.getvalue())
        self.assertTrue(docx.key.endswith(".docx"))
        with self.assertRaises(ValueError):
            manual_original(b"invalid", "docx")


if __name__ == "__main__":
    unittest.main(verbosity=2)
