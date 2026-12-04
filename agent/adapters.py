import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .domain import Address, Claim
from .ports import Entry, Knowledge, Section


def digest(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def read_knowledge(directory: Path) -> Knowledge:
    business, glossary, index = (
        (directory / name).read_text(encoding="utf-8")
        for name in ("BUSINESS.md", "GLOSSARY.md", "INDEX.md")
    )
    contract = (directory / "ARCHITECTURE.md").read_text(encoding="utf-8")
    revisions = (directory / "REVISIONS.md").read_text(encoding="utf-8")
    if "(semantics/intervals.yaml)" not in index:
        raise ValueError("В INDEX.md отсутствует маршрут к каталогу сроков.")
    catalog = json.loads((directory / "semantics/intervals.yaml").read_text(encoding="utf-8"))
    if not isinstance(catalog, dict) or not isinstance(catalog.get("version"), str):
        raise ValueError("Каталогу сроков требуется строковая версия.")
    supported = {
        "parameter": "interval",
        "canonical_unit": "calendar_month",
        "supported_operators_in_mock": ["equality"],
        "applicability_dimensions": ["object", "variant"],
        "evidence_roles": ["target_instruction", "general_requirement", "exception"],
        "relations": ["refers_to", "exception_to"],
    }
    if any(catalog.get(k) != v for k, v in supported.items()):
        raise ValueError("Семантический каталог несовместим с грамматикой сроков v1.")
    rules = catalog.get("rule_ids")
    if not isinstance(rules, dict) or set(rules) != {"general_interval", "explicit_exception", "missing_evidence"}:
        raise ValueError("Неизвестный набор правил каталога.")
    key = digest([business, glossary, index, contract, revisions, catalog])
    return Knowledge(business, glossary, index, catalog["version"], key)


class LocalSnapshot:
    def __init__(self, data: object):
        if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
            raise ValueError("Ожидается объект JSON с массивом sections.")
        self.analysis_date = data.get("analysis_date", date.today().isoformat())
        if not isinstance(self.analysis_date, str):
            raise ValueError("analysis_date должна быть строкой.")
        self.analysis_date = date.fromisoformat(self.analysis_date).isoformat()
        sections = {}
        versions = {}
        for row in data["sections"]:
            keys = ("doc_id", "version", "section_id", "text")
            if not isinstance(row, dict) or any(
                not isinstance(row.get(k), str) or not row[k].strip() for k in keys
            ):
                raise ValueError("Пункт требует непустые строки doc_id, version, section_id, text.")
            address = Address(row["doc_id"], row["section_id"])
            version = row["version"]
            if versions.setdefault(address.doc_id, version) != version:
                raise ValueError(f"В снимке несколько редакций {address.doc_id}.")
            if address in sections:
                raise ValueError(f"Адрес пункта повторяется: {address}.")
            context = {k: row[k] for k in (
                "parent", "parent_id", "heading", "context", "valid_from", "valid_to", "priority",
            ) if k in row}
            entry = Entry(address, version, digest([row["text"], context]))
            sections[address] = Section(entry, row["text"])
        self._sections = MappingProxyType(sections)

    def manifest(self) -> tuple[Entry, ...]:
        return tuple(self._sections[k].entry for k in sorted(self._sections))

    def read(self, address: Address) -> Section:
        return self._sections[address]


MONTHS = r"(?P<months>[0-9]+)\s+месяц(?:а|ев)?"
NAME = r"(?:[^.]|\.(?=[^\s.]))+?"
OBJECT = r"Объект\s+(?P<object>" + NAME + r")\.\s*"
VARIANT = r"Исполнение\s+(?P<variant>" + NAME + r")\.\s*"
INTERVAL = r"Интервал\s+контроля\s*:\s*" + MONTHS + r"\."
BASIS = r"\s*Основание\s*:\s*регламент\s+(?P<ref>\S(?:.*?\S)?)\."
APPENDIX = r"\s*Исключения\s*:\s*приложение\s+(?P<ref>\S(?:.*?\S)?)\."
GRAMMAR = {
    "instruction": OBJECT + VARIANT + INTERVAL + "(?:" + BASIS + ")?",
    "general": OBJECT + INTERVAL + "(?:" + APPENDIX + ")?",
    "exception": OBJECT + r"Для\s+исполнения\s+(?P<variant>.+?)\s+" + INTERVAL,
    "denial": OBJECT + r"Исключение\s+не\s+распространяется\s+на\s+исполнение\s+(?P<variant>" + NAME + r")\.",
}
PATTERNS = [(kind, re.compile(pattern, re.I)) for kind, pattern in GRAMMAR.items()]


class GrammarExtractor:
    version = "mock-calendar-months-v1"

    def extract(self, section: Section, knowledge: Knowledge) -> Claim:
        text = section.text.strip()
        for kind, pattern in PATTERNS:
            match = pattern.fullmatch(text)
            if match:
                fields = match.groupdict()
                months = fields.get("months")
                ref = fields.get("ref")
                return Claim(
                    kind, fields["object"].strip(), (fields.get("variant") or "").strip(),
                    int(months) if months else None, (ref,) if ref else (), match.group(),
                )
        partial = re.match(OBJECT + VARIANT, text, re.I)
        if partial:
            return Claim("instruction", partial["object"], partial["variant"], quote=text)
        return Claim("unknown", quote=text)


class ScopeSearch:
    def __init__(self, claims: Mapping[Address, Claim]):
        self.by_scope = defaultdict(list)
        for address, claim in sorted(claims.items()):
            if claim.kind in {"exception", "denial", "general"}:
                self.by_scope[claim.object_id, claim.variant].append(address)

    def search(self, instruction: Claim) -> tuple[Address, ...]:
        obj = instruction.object_id
        return tuple(self.by_scope[obj, ""] + self.by_scope[obj, instruction.variant])
