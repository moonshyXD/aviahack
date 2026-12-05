"""Read the Russian aircraft airworthiness directives register."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
import re
from urllib.parse import unquote, urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from pypdf.errors import PdfReadError
import requests

from ingestion.domain import Document, Original
from ingestion.files import MAX_FILE_BYTES, read_pdf
from ingestion.http_sources import MAX_HTML_BYTES, download as download_source


BASE = "https://favt.gov.ru"
REGISTRY_PATH = "/dejatelnost-podderzhanie-letnoj-godnosti-"
INDEX_URL = f"{BASE}{REGISTRY_PATH}direktivy-letnoi-godnosti-rossyiskogo-proizvodstva/"
CATALOG_HEADER = ("дата издания", "№ директивы", "текст директивы, решения", "дополнительная информация")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru,en;q=0.8",
}

_DATE = r"\d{1,2}\.\d{1,2}\.\d{4}"
_CLAUSE = r"(?:^|[.!?;]\s+)"
_DIRECTIVE = r"директива(?:\s+(?:л[её]тной\s+годности|лг))?"
_WHOLE_DIRECTIVE = r"\b(?!\s+(?:в\s+части|частично)\b)"
_CANCELLED = re.compile(_CLAUSE + rf"(?:{_DIRECTIVE}\s+)?отменена{_WHOLE_DIRECTIVE}", re.I)
_REPLACED = re.compile(_CLAUSE + rf"(?:{_DIRECTIVE}\s+)?заменена{_WHOLE_DIRECTIVE}", re.I)
_START = re.compile(
    _CLAUSE + rf"(?:дата\s+введения\s+в\s+действие\s*[:–—-]?\s*|"
    rf"(?:{_DIRECTIVE}\s+)?(?:вводится\s+в\s+действие|вступает\s+в\s+силу)\s+с\s+)({_DATE})\b",
    re.I,
)
_END = re.compile(
    _CLAUSE + r"(?:(?:действие\s+директивы(?:\s+л[её]тной\s+годности)?|"
    r"выполнение\s+работ\s+по\s+данной\s+директиве)\s+прекращ(?:ается|ено)|"
    rf"прекращает\s+действие)\s+с\s+({_DATE})\b",
    re.I,
)


@dataclass(frozen=True)
class Attachment:
    number: str
    label: str
    url: str
    issued_on: date
    note: str
    status: str | None
    effective_from: date | None
    effective_until: date | None
    row_index: int


def publisher_url(url: str) -> str:
    address = urlsplit(url)
    if address.scheme != "https" or address.netloc.lower() != "favt.gov.ru":
        raise ValueError("Expected an HTTPS URL on the Rosaviatsiya publications site")
    return url


def download(session: requests.Session, url: str, limit: int) -> tuple[str, bytes]:
    return download_source(
        session, url, limit, publisher_url, publisher="Rosaviatsiya", headers=HEADERS, verify=True,
    )


def _text(cell: Tag) -> str:
    return " ".join(cell.get_text(" ", strip=True).split())


def _tables(data: bytes) -> Iterator[list[list[Tag]]]:
    if not data.strip():
        raise ValueError("Rosaviatsiya page is empty")
    content = BeautifulSoup(data, "html.parser").select_one("#content-text")
    if content is None:
        raise ValueError("Rosaviatsiya page has no register content")
    for table in content.find_all("table"):
        if table.find_parent("table") is not None:
            continue
        yield [
            row.find_all(["td", "th"], recursive=False)
            for row in table.find_all("tr") if row.find_parent("table") is table
        ]


def _link_url(link: Tag, page_url: str) -> str:
    return urldefrag(urljoin(page_url, link["href"].strip())).url


def catalog_urls(data: bytes, page_url: str) -> list[str]:
    publisher_url(page_url)
    index_path = urlsplit(page_url).path
    catalogs: dict[str, None] = {}
    for rows in _tables(data):
        if not rows or tuple(_text(cell).lower() for cell in rows[0]) != ("", "тип*"):
            continue
        for cells in rows[1:]:
            if not cells or not _text(cells[-1]):
                continue
            links = cells[-1].find_all("a", href=True)
            if len(cells) > 2 or not links:
                raise ValueError("Unexpected row in the Rosaviatsiya index")
            for link in links:
                url = publisher_url(_link_url(link, page_url))
                path = urlsplit(url).path
                if not path.startswith(REGISTRY_PATH) or path == index_path:
                    raise ValueError(f"Unexpected Rosaviatsiya catalog URL: {url}")
                catalogs[url] = None
    if not catalogs:
        raise ValueError("Rosaviatsiya index has no aircraft type links")
    return list(catalogs)


def _date(value: str) -> date:
    day, month, year = map(int, value.split("."))
    return date(year, month, day)


def _note_date(pattern: re.Pattern, note: str) -> date | None:
    match = pattern.search(note)
    return _date(match[1]) if match else None


def _status(note: str) -> str | None:
    if _CANCELLED.search(note):
        return "cancelled"
    if _REPLACED.search(note):
        return "replaced"
    return None


def _row_attachments(data: bytes, page_url: str) -> list[Attachment]:
    attachments = []
    row_index = 0
    for rows in _tables(data):
        if not rows or tuple(_text(cell).lower() for cell in rows[0]) != CATALOG_HEADER:
            continue
        for cells in rows[1:]:
            row_index += 1
            if len(cells) != 4:
                raise ValueError(f"Unexpected columns in Rosaviatsiya catalog row {row_index}: {page_url}")
            issued, number, _, note = map(_text, cells)
            if not number or not re.fullmatch(_DATE, issued):
                raise ValueError(f"Invalid directive number or issue date in {page_url}, row {row_index}")
            issued_on = _date(issued)
            status = _status(note)
            effective_from = _note_date(_START, note)
            effective_until = _note_date(_END, note)
            links = []
            for link in cells[2].find_all("a", href=True):
                url = _link_url(link, page_url)
                if unquote(urlsplit(url).path).lower().endswith(".pdf"):
                    links.append((publisher_url(url), _text(link)))
            if not links:
                raise ValueError(f"Missing PDF links in Rosaviatsiya catalog {page_url}, row {row_index}")
            attachments.extend(
                Attachment(number, label, url, issued_on, note, status, effective_from, effective_until, row_index)
                for url, label in links
            )
    if not attachments:
        raise ValueError(f"Rosaviatsiya catalog has no directive rows: {page_url}")
    return attachments


def attachments_in_catalog(data: bytes, page_url: str, as_of: date) -> list[Attachment]:
    """Return one attachment per link on each eligible register row."""
    publisher_url(page_url)
    attachments = _row_attachments(data, page_url)
    cancelled = {item.number.casefold() for item in attachments if item.status == "cancelled"}
    return [
        item for item in attachments
        if item.number.casefold() not in cancelled
        and item.status is None
        and (item.effective_from is None or item.effective_from <= as_of)
        and (item.effective_until is None or as_of < item.effective_until)
    ]


def fetch_attachment(
    session: requests.Session, attachment: Attachment, catalog_url: str, *, card: bytes | None = None,
) -> Document:
    """Fetch and validate a PDF, leaving HTTP failures for the caller to handle."""
    publisher_url(catalog_url)
    file_url, data = download(session, attachment.url, MAX_FILE_BYTES)
    try:
        read_pdf(data)
    except PdfReadError as error:
        raise ValueError(f"Invalid PDF from Rosaviatsiya: {file_url}") from error
    filename = unquote(urlsplit(attachment.url).path).rsplit("/", 1)[-1]
    return Document(
        source="rosaviatsiya", reference=attachment.url, filename=filename, file=Original(data),
        number=attachment.number, title=attachment.label, file_url=file_url, card_url=catalog_url,
        card=Original(card) if card is not None else None,
    )
