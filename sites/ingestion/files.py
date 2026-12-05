from io import BytesIO
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader

from ingestion.domain import Original


MAX_FILE_BYTES = 48 * 1024 * 1024


def read_pdf(data: bytes) -> PdfReader:
    if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-65536:]:
        raise ValueError("Incomplete PDF or unexpected file type")
    reader = PdfReader(BytesIO(data), strict=False)
    if reader.is_encrypted or not len(reader.pages):
        raise ValueError("PDF is encrypted or has no pages")
    return reader


def manual_original(data: bytes, extension: str) -> Original:
    if extension not in ("pdf", "docx", "txt"):
        raise ValueError(f"Unsupported document extension: {extension}")
    if not data or len(data) > MAX_FILE_BYTES:
        raise ValueError("Empty or oversized document")
    if extension == "pdf":
        read_pdf(data)
    elif extension == "docx":
        try:
            with ZipFile(BytesIO(data)) as archive:
                for part in ("[Content_Types].xml", "word/document.xml"):
                    if archive.getinfo(part).file_size == 0:
                        raise ValueError(f"Empty DOCX part: {part}")
        except (BadZipFile, KeyError) as error:
            raise ValueError("Invalid DOCX package") from error
    elif b"\x00" in data:
        raise ValueError("Unexpected binary data in TXT")
    return Original(data)
