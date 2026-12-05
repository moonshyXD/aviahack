import re
from urllib.parse import unquote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

from ingestion.domain import Document, Original
from ingestion.files import MAX_FILE_BYTES, read_pdf


BASE = "https://ad.easa.europa.eu"
NUMBER = re.compile(r"[0-9]{4}-[0-9]{4}(?:R[0-9]+)?(?:-E)?", re.I)
ATR72 = re.compile(r"\bATR[\s-]*72\b", re.I)
MAX_HTML_BYTES = 3 * 1024 * 1024


def publisher_url(url: str) -> str:
    address = urlsplit(url)
    if address.scheme != "https" or address.netloc != "ad.easa.europa.eu":
        raise ValueError("Expected an HTTPS URL on the EASA publications site")
    return url


def download(session: requests.Session, url: str, limit: int) -> tuple[str, bytes]:
    for _ in range(4):
        with session.get(publisher_url(url), stream=True, allow_redirects=False, timeout=(6, 35)) as res:
            if res.is_redirect:
                url = urljoin(url, res.headers["Location"])
                continue
            res.raise_for_status()
            if res.status_code != 200:
                raise ValueError(f"Incomplete HTTP response ({res.status_code})")
            body = bytearray()
            for chunk in res.iter_content(chunk_size=65536):
                if len(body) + len(chunk) > limit:
                    raise ValueError(f"Source exceeds the {limit}-byte limit")
                body.extend(chunk)
            if not body:
                raise ValueError("Source returned an empty body")
            return url, bytes(body)
    raise ValueError("Too many redirects from EASA")


def card_fields(soup: BeautifulSoup) -> dict[str, str]:
    fields = {}
    for row in soup.select("table.table-detail tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) == 2:
            fields[cells[0].get_text(" ", strip=True)] = cells[1].get_text(" ", strip=True)
    return fields


def card_details(card: bytes, card_url: str, number: str) -> tuple[str, str, str]:
    soup = BeautifulSoup(card, "html.parser")
    fields = card_fields(soup)
    heading = soup.select_one("#toolbar-title h2")
    if fields.get("Number", "").upper() != number.upper() or heading is None:
        raise ValueError(f"Unexpected publisher card for {number}")
    subject = heading.get_text(" ", strip=True).partition(":")[2].strip()
    attachments = {}
    for link in soup.select("a[href]"):
        url = urljoin(card_url, link["href"])
        parts = unquote(urlsplit(url).path).split("/")
        if len(parts) != 4 or parts[1] != "blob":
            continue
        filename, attachment_id = parts[2:]
        if not attachment_id.upper().startswith((f"AD_{number.upper()}_", f"EAD_{number.upper()}_")):
            continue
        if is_directive_pdf(filename, number):
            attachments[publisher_url(url)] = filename
    if len(attachments) != 1:
        raise ValueError(f"Expected one directive PDF for {number}, found {len(attachments)}")
    url, filename = next(iter(attachments.items()))
    return subject, url, filename


def is_directive_pdf(filename: str, number: str) -> bool:
    stem, _, extension = filename.upper().rpartition(".")
    compact = re.sub(r"[-_ ]", "", stem)
    number = number.upper().replace("-", "")
    return extension == "PDF" and re.fullmatch(
        rf"EASAE?AD{re.escape(number)}(?:C[0-9]+|CORR(?:ECTED)?|SUPERSEDED|CANCELLED|EN)*", compact,
    ) is not None


def fetch_directive(session: requests.Session, number: str) -> Document:
    if not NUMBER.fullmatch(number):
        raise ValueError("Invalid EASA directive number")
    card_url, card = download(session, f"{BASE}/ad/{number}", MAX_HTML_BYTES)
    subject, url, filename = card_details(card, card_url, number)
    file_url, data = download(session, url, MAX_FILE_BYTES)
    reader = read_pdf(data)
    if not subject or subject.upper().startswith(("SUPERSEDED", "CANCELLED", "WITHDRAWN")):
        front = reader.pages[0].extract_text() or ""
        match = re.search(
            r"^\s*ATA\s+\d+\s*[-–—]\s*(.+?)^\s*(?:Manufacturer(?:\(s\)|s)?|Applicability)\s*:",
            front, re.MULTILINE | re.DOTALL | re.IGNORECASE,
        )
        if not match:
            raise ValueError(f"Could not identify the directive title in {number}")
        subject = " ".join(match.group(1).split())
    return Document(
        source="easa", reference=number, number=number, title=subject,
        filename=filename, file_url=file_url, file=Original(data),
        card_url=card_url, card=Original(card),
    )


def fetch_catalog(session: requests.Session, page: int) -> tuple[Document, list[str]]:
    if type(page) is not int or not 1 <= page <= 500:
        raise ValueError("Catalog page must be an integer from 1 to 500")
    query = urlencode({"fi_action": "simple", "fi_keyword": "ATR 72"})
    path = "" if page == 1 else f"page-{page}/"
    url, data = download(session, f"{BASE}/search/simple/result/{path}?{query}", MAX_HTML_BYTES)
    snapshot = Document(
        source="easa-catalog", reference=url, filename=f"atr72-page-{page}.html",
        title=f"EASA ATR 72, page {page}", file_url=url, file=Original(data),
    )
    return snapshot, numbers_in_catalog(snapshot)


def numbers_in_catalog(snapshot: Document) -> list[str]:
    url = snapshot.reference
    soup = BeautifulSoup(snapshot.file.data, "html.parser")
    table = soup.select_one("table.ad-list")
    if table is None:
        raise ValueError("EASA catalog has no results table")
    numbers = []
    for row in table.select("tr"):
        link = row.select_one("a.easa_cd[href]")
        if link is None:
            continue
        number = link.get_text(strip=True).upper()
        if not NUMBER.fullmatch(number):
            continue
        if not any(ATR72.search(label.get_text(" ", strip=True)) for label in row.select("li.type, li.model")):
            continue
        if publisher_url(urljoin(url, link["href"])) != f"{BASE}/ad/{number}":
            raise ValueError(f"Unexpected catalog card link for {number}")
        if number not in numbers:
            numbers.append(number)
    return numbers
