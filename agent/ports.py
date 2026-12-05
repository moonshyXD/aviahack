"""Application-owned read and extraction contracts."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .domain import Address, Claim
from .review import ReviewPolicy


@dataclass(frozen=True)
class Entry:
    """content_key identifies the section text and inherited analysis context."""

    address: Address
    version: str
    content_key: str
    case_id: str = ""
    source_file: str = ""
    prior_versions: tuple[str, ...] = ()
    source_version: str = ""
    requirement_id: str = ""
    scope_quote: str = ""
    effective_quote: str = ""
    physical_page: int | None = None
    read_issue: str = ""


@dataclass(frozen=True)
class Section:
    entry: Entry
    text: str

    def contains_quote(self, quote: str) -> bool:
        return isinstance(quote, str) and bool(quote.strip()) and quote in self.text


@dataclass(frozen=True)
class Knowledge:
    business: str
    glossary: str
    index: str
    catalog_version: str
    fingerprint: str
    review_policy: ReviewPolicy
    duration_patterns: tuple[tuple[str, str], ...] = ()


class Snapshot(Protocol):
    """One immutable manifest with unique addresses and one version per document."""

    analysis_date: str

    def manifest(self) -> tuple[Entry, ...]: ...

    def read(self, address: Address) -> Section:
        """Return the advertised section, raising KeyError or OSError if unavailable."""
        ...


@runtime_checkable
class EditionArchive(Protocol):
    def previous_edition(self, document: str, version: str) -> Snapshot | None: ...


class Extractor(Protocol):
    version: str

    def extract(self, section: Section, knowledge: Knowledge) -> Claim: ...


class CandidateSearch(Protocol):
    """Return candidate addresses. The result can be incomplete or include stale hits."""

    def search(self, instruction: Claim) -> tuple[Address, ...]: ...
