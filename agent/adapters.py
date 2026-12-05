import hashlib
import json
import re
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Mapping
from urllib.parse import quote

from .compound import operation, requirement_key, split_requirements
from .document_input import DocumentSection
from .domain import Address, Claim
from .english import extract_english
from .natural import SECTION_LINK, explicit_references, extract_natural, object_name, variant_name
from .ports import Entry, Knowledge, Section
from .review import ReviewPolicy
from .rosaviatsiya import extract_rosaviatsiya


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
    durations = catalog.get("duration_parameters")
    if not isinstance(durations, dict) or not durations:
        raise ValueError("Каталогу требуется словарь видов продолжительности.")
    for name, pattern in durations.items():
        if not re.fullmatch(r"[a-z][a-z_]*", name) or not isinstance(pattern, str) or not pattern:
            raise ValueError("Некорректное описание параметра продолжительности.")
        try:
            re.compile(pattern, re.I)
        except re.error as error:
            raise ValueError(f"Некорректное правило параметра {name}.") from error
    review_data = json.loads((directory / "semantics/review.yaml").read_text(encoding="utf-8"))
    if not isinstance(review_data, dict) or (set(review_data) - {"scale_max"}) != {"version", "threshold", "uncertainty_floor", "base_scores"}:
        raise ValueError("Некорректный каталог правил участия эксперта.")
    review_policy = ReviewPolicy(**review_data)
    key = digest([business, glossary, index, contract, revisions, catalog, review_data])
    return Knowledge(business, glossary, index, catalog["version"], key, review_policy, tuple(durations.items()))


class LocalSnapshot:
    def __init__(self, data: object, *, natural: bool = False, warnings=(), archive=None):
        self.warnings = tuple(warnings)
        self._archive = archive or {}
        self._archive_views = {}
        self.documents = {}
        if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
            raise ValueError("Ожидается объект JSON с массивом sections.")
        self.analysis_date = data.get("analysis_date", date.today().isoformat())
        if not isinstance(self.analysis_date, str):
            raise ValueError("analysis_date должна быть строкой.")
        self.analysis_date = date.fromisoformat(self.analysis_date).isoformat()
        sections = {}
        seen = set()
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
            if address in seen:
                raise ValueError(f"Адрес пункта повторяется: {address}.")
            seen.add(address)
            context = {k: row[k] for k in (
                "parent", "parent_id", "heading", "context", "valid_from", "valid_to", "priority",
            ) if k in row}
            if natural:
                metadata = {k: row[k] for k in ("role", "object_id", "variant", "priority", "basis", "heading")}
                metadata["clause_heading"] = row.get("clause_heading", "")
                metadata["condition"] = row.get("condition", "")
                metadata["columns"] = tuple(row.get("columns", ()))
                metadata["context_sections"] = tuple(row.get("context_sections", ()))
                metadata["uncertain_header"] = row.get("uncertain_header", False)
                metadata["version_quote"] = row.get("version_quote", "")
                if address.section_id == "@edition" and address.doc_id in self._archive:
                    context["history"] = self._archive[address.doc_id]
                prior_versions = tuple(v for v in row.get("prior_versions", ()) if v != "не указана")
                context.update(metadata, source_file=row["source_file"], prior_versions=prior_versions, scope_quote=row.get("scope_quote", ""))
                if address.doc_id not in self.documents or address.section_id == "@edition":
                    self.documents[address.doc_id] = dict(
                        doc_id=address.doc_id, version=version, source_file=row["source_file"],
                        metadata_quotes=row["metadata_quotes"],
                    )
                case_id = "/".join(quote(part, safe="") for part in (address.doc_id, address.section_id))
                context.update(physical_page=row.get("physical_page"), read_issue=row.get("read_issue", ""))
                entry = Entry(address, version, digest([row["text"], context]),
                              physical_page=context["physical_page"], read_issue=context["read_issue"],
                              case_id=case_id, source_file=row["source_file"], prior_versions=prior_versions, scope_quote=row.get("scope_quote", ""),
                              source_version=row.get("source_version", ""), effective_quote=row.get("effective_quote", ""))
                section = DocumentSection(entry, row["text"], **metadata)
                parts = split_requirements(section)
                if not parts:
                    kind = operation(section.text)
                    logical_id = case_id + "~" + quote(requirement_key(section.text, kind), safe="") if kind else case_id
                    sections[address] = replace(section, entry=replace(entry, requirement_id=logical_id))
                for key, part in parts:
                    logical = replace(address, fragment=key)
                    if logical in sections:
                        raise ValueError(f"Неоднозначный адрес требования: {logical}.")
                    content = digest([part.text, part.object_id, part.variant, part.basis, part.heading,
                                      part.role, part.priority, part.condition, part.clause_heading, part.context_sections, part.entry.scope_quote])
                    logical_id = case_id + "~" + quote(key, safe="")
                    child = replace(part.entry, address=logical, content_key=content,
                                    case_id=logical_id, requirement_id=logical_id)
                    sections[logical] = replace(part, entry=child)
            else:
                entry = Entry(address, version, digest([row["text"], context]))
                sections[address] = Section(entry, row["text"])
        self._sections = MappingProxyType(sections)

    def manifest(self) -> tuple[Entry, ...]:
        return tuple(self._sections[k].entry for k in sorted(self._sections))

    def read(self, address: Address) -> Section:
        return self._sections[address]

    def previous_edition(self, document: str, version: str):
        key = (document, version)
        rows = self._archive.get(document, {}).get(version)
        if rows is None:
            return None
        if key not in self._archive_views:
            self._archive_views[key] = LocalSnapshot({"analysis_date": self.analysis_date, "sections": rows}, natural=True)
        return self._archive_views[key]


MONTHS = r"(?P<months>[0-9]+)\s+месяц(?:а|ев)?"
NAME = r"(?:[^.]|\.(?=[^\s.]))+?"
OBJECT = r"Объект\s+(?P<object>" + NAME + r")\.\s*"
VARIANT = r"Исполнение\s+(?P<variant>" + NAME + r")\.\s*"
INTERVAL = r"Интервал\s+контроля\s*:\s*" + MONTHS + r"\."
BASIS = r"\s*Основание\s*:\s*регламент\s+(?P<ref>" + NAME + r")\."
APPENDIX = r"\s*Исключения\s*:\s*приложение\s+(?P<ref>" + NAME + r")\."
GRAMMAR = {
    "instruction": OBJECT + VARIANT + INTERVAL + "(?:" + BASIS + ")?",
    "general": OBJECT + INTERVAL + "(?:" + APPENDIX + ")?",
    "exception": OBJECT + r"Для\s+исполнения\s+(?P<variant>.+?)\s+" + INTERVAL,
    "denial": OBJECT + r"Исключение\s+не\s+распространяется\s+на\s+исполнение\s+(?P<variant>" + NAME + r")\.",
}
PATTERNS = [(kind, re.compile(pattern, re.I)) for kind, pattern in GRAMMAR.items()]


class GrammarExtractor:
    version = "local-bilingual-requirements-v20"

    def extract(self, section: Section, knowledge: Knowledge) -> Claim:
        text = section.text.strip()
        if isinstance(section, DocumentSection):
            if section.role == "context":
                return Claim("context", quote=text, parameter="section_context")
            if section.role == "pdf_uncertain":
                return Claim("unknown", quote=section.text)
            russian = extract_rosaviatsiya(section)
            if russian is not None:
                return russian
            bilingual = extract_english(section)
            if bilingual is not None:
                return bilingual
        for kind, pattern in PATTERNS:
            match = pattern.fullmatch(text)
            if match:
                fields = match.groupdict()
                months = fields.get("months")
                ref = fields.get("ref")
                claim = Claim(
                    kind, fields["object"].strip(), (fields.get("variant") or "").strip(),
                    int(months) if months else None, (ref,) if ref else (), match.group(),
                )
                if isinstance(section, DocumentSection):
                    if section.basis and not ref:
                        return extract_natural(section, knowledge.duration_patterns)
                    if ref and (SECTION_LINK.search(text) or explicit_references(text)[0] != (ref,)):
                        return extract_natural(section, knowledge.duration_patterns)
                    if section.role and section.role != kind and not (
                        section.role == "exception" and kind == "denial"
                    ):
                        return extract_natural(section, knowledge.duration_patterns)
                    return replace(claim, object_id=object_name(claim.object_id),
                                   variant=variant_name(claim.variant or section.variant), priority=section.priority,
                                   condition=section.condition, context_sections=section.context_sections,
                                   ambiguous_variant=section.ambiguous_variant)
                return claim if variant_name(claim.variant) or not claim.variant else replace(claim, variant="")
        if isinstance(section, DocumentSection):
            return extract_natural(section, knowledge.duration_patterns)
        partial = re.match(OBJECT + VARIANT, text, re.I)
        if partial:
            return Claim("instruction", partial["object"], partial["variant"], quote=text)
        return Claim("unknown", quote=text)


class ScopeSearch:
    def __init__(self, claims: Mapping[Address, Claim]):
        self.by_scope = defaultdict(list)
        self.by_object = defaultdict(list)
        for address, claim in sorted(claims.items()):
            if claim.kind in {"exception", "denial", "general"} or (address.fragment and claim.kind == "unknown"):
                self.by_scope[claim.object_id, claim.variant].append(address)
                self.by_object[claim.object_id].append(address)

    def search(self, instruction: Claim) -> tuple[Address, ...]:
        obj = instruction.object_id
        if not instruction.variant:
            return tuple(self.by_object[obj])
        return tuple(self.by_scope[obj, ""] + self.by_scope[obj, instruction.variant])
