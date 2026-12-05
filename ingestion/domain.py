from dataclasses import asdict, dataclass
from datetime import date, datetime
from functools import cached_property
from hashlib import sha256
import json
from uuid import NAMESPACE_URL, UUID, uuid5


@dataclass(frozen=True)
class Original:
    data: bytes

    @cached_property
    def extension(self) -> str:
        if self.data.startswith(b"%PDF-"):
            return "pdf"
        if self.data.startswith(b"PK\x03\x04"):
            return "docx"
        prefix = self.data[:512].removeprefix(b"\xef\xbb\xbf").lstrip().lower()
        if prefix.startswith((b"<!doctype html", b"<html")):
            return "html"
        return "txt"

    @property
    def content_type(self) -> str:
        return {
            "pdf": "application/pdf", "html": "text/html", "txt": "text/plain",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }[self.extension]

    @cached_property
    def digest(self) -> str:
        return sha256(self.data).hexdigest()

    @property
    def key(self) -> str:
        return f"originals/sha256/{self.digest}.{self.extension}"


@dataclass(frozen=True)
class Document:
    source: str
    reference: str
    filename: str
    file: Original
    number: str | None = None
    title: str | None = None
    file_url: str | None = None
    card: Original | None = None
    card_url: str | None = None
    downloaded_at: str | None = None


@dataclass(frozen=True)
class Capture:
    document: Document
    received_at: datetime


@dataclass(frozen=True)
class Observation:
    source: str
    reference: str
    filename: str
    number: str | None
    title: str | None
    file_url: str | None
    file_sha256: str
    file_key: str
    card_url: str | None
    card_sha256: str | None
    card_key: str | None
    downloaded_at: str | None

    @classmethod
    def from_document(cls, document: Document) -> "Observation":
        card = document.card
        return cls(
            source=document.source, reference=document.reference, filename=document.filename,
            number=document.number, title=document.title, file_url=document.file_url,
            file_sha256=document.file.digest, file_key=document.file.key,
            card_url=document.card_url, card_sha256=card.digest if card else None,
            card_key=card.key if card else None,
            downloaded_at=document.downloaded_at,
        )

    @property
    def fingerprint(self) -> str:
        fields = json.dumps(asdict(self), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256(fields.encode()).hexdigest()


@dataclass(frozen=True)
class SourceEvent:
    key: str
    observation: Observation
    received: datetime
    first_seen: datetime | None = None

    @property
    def capture_id(self) -> UUID:
        if self.key.startswith("legacy-pending/"):
            return UUID(self.key.split("/")[1].removesuffix(".json"))
        return uuid5(NAMESPACE_URL, self.key)


@dataclass(frozen=True)
class Fragment:
    locator: str
    address: dict
    text: str


@dataclass(frozen=True)
class Edition:
    namespace: str
    code: str
    version: str
    issued: date | None
    effective: date | None
    metadata: dict
