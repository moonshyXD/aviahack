from datetime import date
from io import BytesIO
import re
from zipfile import ZipFile

from bs4 import BeautifulSoup
from lxml import etree

from ingestion.domain import Document, Edition, Fragment, Original
from ingestion.easa import card_fields
from ingestion.files import MAX_FILE_BYTES, read_pdf


def edition(document: Document, fragments: list[Fragment]) -> Edition:
    if document.source == "easa":
        fields = card_fields(BeautifulSoup(document.card.data, "html.parser"))
        number = document.number
        if not number or fields.get("Number", "").upper() != number.upper():
            raise ValueError(f"Card number differs from the original: {number}")
        code, version = number, "issue:original"
        revision = re.fullmatch(r"(.+)R(\d+)", number)
        if revision:
            predecessor = re.search(r"revises EASA AD ([\d-]+)(?:R\d+)?\b", fields.get("Revision", ""), re.I)
            if predecessor and predecessor[1] == revision[1]:
                code, version = revision[1], f"R{revision[2]}"
            else:
                version = f"issue:{number}"
        issued = fields.get("Issue date")
        effective = fields.get("Effective date")
        return Edition("EASA:AD", code, version, date.fromisoformat(issued) if issued else None,
                       date.fromisoformat(effective) if effective else None, fields)

    code = document.number or f"file:{document.reference}"
    for part in fragments[:6]:
        match = re.match(r"^\s*(?:редакция|версия|version)\s*[:№]?\s*(\S+)", part.text, re.I)
        if match:
            return Edition(document.source, code, match[1], None, None, {})
    return Edition(document.source, code, f"source:{document.file.digest}", None, None, {})


def document_fragments(original: Original) -> tuple[str, list[Fragment]]:
    if original.extension == "pdf":
        parts = []
        for page_no, page in enumerate(read_pdf(original.data).pages, 1):
            text = page.extract_text() or ""
            if text.strip():
                parts.append(Fragment(f"page:{page_no}", {"page": page_no}, text))
        parser = "pypdf/6.21.4:pages-v1"
    elif original.extension == "docx":
        parts = docx_paragraphs(original.data)
        parser = "wordprocessingml:paragraphs-v1"
    else:
        try:
            content = original.data.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = original.data.decode("cp1251")
        parts = [Fragment(f"line:{i}", {"line": i}, text)
                 for i, text in enumerate(content.splitlines(), 1) if text.strip()]
        parser = "txt:lines-v1"
    return parser, parts


def docx_paragraphs(data: bytes) -> list[Fragment]:
    with ZipFile(BytesIO(data)) as archive:
        part = archive.getinfo("word/document.xml")
        if part.file_size > MAX_FILE_BYTES:
            raise ValueError("DOCX text exceeds the extraction limit")
        xml = etree.fromstring(archive.read(part), etree.XMLParser(resolve_entities=False, no_network=True))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    fragments = []
    for index, paragraph in enumerate(xml.xpath("//w:body//w:p", namespaces=ns), 1):
        pieces = []
        for element in paragraph.xpath(".//w:t | .//w:tab | .//w:br | .//w:cr", namespaces=ns):
            tag = etree.QName(element).localname
            if tag == "t":
                pieces.append(element.text or "")
            else:
                pieces.append("\t" if tag == "tab" else "\n")
        text = "".join(pieces)
        if text.strip():
            fragments.append(Fragment(f"word/document.xml:p:{index}", {"part": "word/document.xml", "paragraph": index}, text))
    return fragments
