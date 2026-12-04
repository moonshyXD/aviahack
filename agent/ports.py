"""Application-owned read and extraction contracts."""

from dataclasses import dataclass
from typing import Protocol

from .domain import Address, Claim


@dataclass(frozen=True)
class Entry:
    address: Address
    version: str
    content_key: str


@dataclass(frozen=True)
class Section:
    entry: Entry
    text: str


@dataclass(frozen=True)
class Knowledge:
    business: str
    glossary: str
    index: str
    catalog_version: str
    fingerprint: str


class Snapshot(Protocol):
    analysis_date: str

    def manifest(self) -> tuple[Entry, ...]: ...
    def read(self, address: Address) -> Section: ...


class Extractor(Protocol):
    version: str

    def extract(self, section: Section, knowledge: Knowledge) -> Claim: ...


class CandidateSearch(Protocol):
    def search(self, instruction: Claim) -> tuple[Address, ...]: ...
