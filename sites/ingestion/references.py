"""Extract explicit references from the text retained in source fragments."""

from collections.abc import Iterator
from dataclasses import dataclass
import re

from ingestion.domain import Edition, Fragment


REFERENCE_EXTRACTOR_VERSION = "explicit-references-v3"

_DASH = r"[-‐‑–]"
_SECTION = r"[0-9]+(?:\.[0-9]+)*(?:\([a-z0-9]+\))?"
_SECTION_LABEL = r"(?:п(?:ункт\w*)?\.?|(?:sub)?paragraphs?|sec(?:tion)?\.?)"
_SECTION_SUFFIX = rf"(?:\s*[,;]\s*{_SECTION_LABEL}\s*\(?(?P<section>{_SECTION})\)?)?"
_FOREIGN_ISSUER = (
    r"Federal\s+Aviation\s+Administration(?:\s*\(FAA\))?|"
    r"\(FAA\)|FAA|DGAC|TCCA|CASA|UK\s+CAA|ANAC|foreign"
)
_AD = re.compile(
    rf"(?<!\w)(?:(?P<issuer>EASA|{_FOREIGN_ISSUER})\s+)?(?:AD|Airworthiness\s+Directive)\s+"
    rf"(?P<number_label>No\.?\s*[:.]?\s*)?"
    rf"(?P<year>[0-9]{{4}}){_DASH}\s*(?P<number>[0-9]{{4}})"
    rf"(?P<revision>R[0-9]+)?(?![\w‐‑–-])"
    rf"(?P<original>\s*[,\(]?\s*(?:at\s+(?:its\s+)?)?original\s+issue\b\)?)?"
    rf"{_SECTION_SUFFIX}",
    re.IGNORECASE,
)
_AD_RELATION = re.compile(
    r"(?:\bthis\s+(?:AD|airworthiness\s+directive|directive)\s+(?:hereby\s+)?"
    r"(?P<assertion>supersedes|revises)\s+"
    r"|(?:^|\n)[^\S\n]*(?P<label>supersedure|supersedes|revises)\s*:\s*"
    r"|(?:^|\n)[^\S\n]*(?P<verb>supersedes|revises)\s+)$",
    re.IGNORECASE,
)
_AD_LIST_JOIN = re.compile(r"\s*(?:,\s*(?:(?:and|or|nor)\s+)?|(?:and|or|nor)\s+)", re.IGNORECASE)
_PARAGRAPH_BREAK = re.compile(r"\n[^\S\n]*\n")
_CLAUSE_TEXT = r"(?:[^.!?;\n]|\.(?=[0-9])|\n(?![^\S\n]*\n))*"
_CONDITION_WORDS = r"\b(?:only\s+if|if|whether|when|assuming|provided\s+that|unless)\b"
_AD_CONDITION = re.compile(
    rf"{_CONDITION_WORDS}{_CLAUSE_TEXT}\Z", re.IGNORECASE,
)
_AD_TRAILING_CONDITION = re.compile(
    rf"[^\S\n]*,?[^\S\n]*(?:\n[^\S\n]*)?{_CONDITION_WORDS}{_CLAUSE_TEXT}", re.IGNORECASE,
)
_TLD = re.compile(
    rf"\bATR\s*{_DASH}?\s*72(?:\s+|{_DASH})"
    r"(?:TLD|Time\s+Limits\s+Document(?:\s*\(TLD\))?)"
    r"\s+(?:at\s+)?rev(?:ision|\.)?\s*[:№]?\s*(?P<revision>[0-9]+)\b",
    re.IGNORECASE,
)
_PUBLICATION_ISSUE = r"(?:(?:\s*,)?\s+(?:(?P<original>original\s+issue)|issue\s+(?P<issue>[0-9]+))\b)?"
_PUBLICATIONS = (
    ("SAFRAN:SB", re.compile(
        rf"\bSafran\s+(?:Service\s+Bulletin(?:\s+\(vendor\))?\s+)?SB\s+"
        rf"(?P<code>[0-9]{{2}}{_DASH}[0-9]{{4}})(?![\w/‐‑–-]){_PUBLICATION_ISSUE}", re.IGNORECASE,
    )),
    ("ATR:AOM", re.compile(
        rf"\bATR\s+(?:AOM|Airworthiness\s+Operators?\s+Message\s+\(AOM\))(?:\s*:)?\s+"
        rf"(?P<code>[0-9]{{4}}/[0-9]{{2}})(?![\w/‐‑–-]){_PUBLICATION_ISSUE}", re.IGNORECASE,
    )),
)
_RU_DOCUMENT_NAME = r"(?:регламент\w*|инструкци\w*|документ\w*|стандарт\w*|приложени\w*|приказ\w*|положени\w*)"
_RU_DOCUMENT = (
    rf"{_RU_DOCUMENT_NAME}\s+(?:№\s*)?[«„\"]?"
    rf"(?P<code>[A-ZА-ЯЁ]+{_DASH}?[0-9]+(?:{_DASH}[A-ZА-ЯЁ0-9]+)*)"
    r"(?![\w‐‑–-])[»“\"]?"
)
_RU_EDITION = r"(?:\s*,?\s*\(?(?:в\s+)?ред(?:акци\w*|\.)\s*[:№]?\s*(?P<edition>[0-9]+)\b\)?)?"
_RU_SECTION = rf"(?:п(?:ункт\w*)?\.?|подпункт\w*)\s*(?P<section>{_SECTION})"
_RU_CUE = r"(?:см(?:отри(?:те)?)?\.|согласно|по|в\s+соответствии\s+со?|на\s+основании)\s+"
_RU_SECTION_FIRST = re.compile(
    rf"\b(?:{_RU_CUE})?(?P<target>{_RU_SECTION}\s+(?:в\s+)?{_RU_DOCUMENT}{_RU_EDITION})",
    re.IGNORECASE,
)
_RU_DOCUMENT_FIRST = re.compile(
    rf"\b(?:{_RU_CUE}|(?:основани[ея]|ссылка)\s*:\s*)"
    rf"(?P<target>{_RU_DOCUMENT}{_RU_EDITION}(?:\s*,\s*{_RU_SECTION})?)",
    re.IGNORECASE,
)
_RU_LETTER_STANDARD = re.compile(
    rf"\b(?P<cue>{_RU_CUE}|(?:основани[ея]|ссылка)\s*:\s*)"
    r"(?P<target>стандарт\w*\s+(?:№\s*)?[«„\"]?(?P<code>(?-i:[A-ZА-ЯЁ]))"
    rf"(?![\w‐‑–-])[»“\"]?{_RU_EDITION}(?:\s*,\s*{_RU_SECTION})?)",
    re.IGNORECASE,
)
_RU_RELATION = re.compile(
    r"(?P<cue>\bнастоящ(?:ий|ая|ее)\s+"
    r"(?:регламент|инструкция|документ|стандарт|приложение|приказ|положение)\s+"
    r"(?P<assertion>заменяет|пересматривает)\s+"
    r"|(?:^|\n)[^\S\n]*(?P<label>взамен|заменяет|пересматривает)\s*:?\s+)"
    rf"(?P<target>{_RU_DOCUMENT}{_RU_EDITION})",
    re.IGNORECASE,
)
_UNIDENTIFIED = (
    re.compile(
        rf"\b{_RU_CUE}(?P<target>(?:{_SECTION_LABEL}\s*{_SECTION}\s+(?:в\s+)?)?"
        r"(?:(?:действующ\w*|утвержд[её]нн\w*|соответствующ\w*|внутренн\w*|"
        r"локальн\w*|техническ\w*)\s+){0,2}"
        r"(?:приложени\w*\s+(?:[A-ZА-ЯЁ]|[0-9]+)\b"
        rf"|{_RU_DOCUMENT_NAME}\b(?:\s+[«\"][^»\"\n]{{1,120}}[»\"])?))",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:see|refer\s+to|in\s+accordance\s+with)\s+"
        r"(?P<target>(?:the\s+)?(?:annex|appendix)\s+(?:[a-z]|[ivxlcdm]+|[0-9]+)\b"
        r"|(?:the\s+)?(?:(?:applicable|approved|current|maintenance|operating)\s+){1,2}"
        r"(?:manual|regulation|instruction|standard|procedure)\b)",
        re.IGNORECASE,
    ),
)
_BASIS = re.compile(
    r"^[^\S\n]*(?:основани[ея]|(?:(?:legal|normative)\s+)?basis)[^\S\n]*:"
    r"[^\S\n]*(?:\n[^\S\n]*)?(?P<target>[^\s;][^\n;]*)",
    re.IGNORECASE | re.MULTILINE,
)
_NO_BASIS = re.compile(
    r"^(?:[-–—]+[.\s]*$|(?:нет|отсутствует|не\s+(?:применимо|применяется|указано)|"
    r"none|n/?a|not\s+(?:applicable|specified))\b)",
    re.IGNORECASE,
)
_NEGATION = re.compile(
    r"\b(?:not\s+(?:applicable\s+to|a\s+reference\s+to|"
    r"(?:expressly\s+)?(?:supersede|revise|cite|apply\s+to|refer\s+to|see|use))|"
    r"neither(?:\s+(?:supersedes|revises|cites))?|не\s+(?:см\.|согласно|в\s+соответствии\s+со?|ссыла\w*\s+на|применя\w*|"
    r"руководствоваться|заменя\w*|отменя\w*|является\s+основанием))\s*$",
    re.IGNORECASE,
)
_HYPOTHETICAL = re.compile(
    r"\b(?:if|whether|when|assuming(?:\s+that)?|если|ли)\s*$",
    re.IGNORECASE,
)
_NORMALIZE_DASH = str.maketrans("‐‑–", "---")


@dataclass(frozen=True)
class Reference:
    kind: str
    target_literal: str
    target_namespace: str | None
    target_code: str | None
    target_edition_key: str | None
    target_locator_key: str | None
    fragment_locator: str
    start_char: int
    end_char: int


def _section_key(section: str | None) -> str | None:
    return f"section:{section.lower()}" if section is not None else None


def _prefix(previous: Fragment | None, fragment: Fragment) -> str:
    if previous is None or previous.address.get("part") != fragment.address.get("part"):
        return ""
    # Blank lines and pages are omitted by the text adapters. Do not join across such gaps.
    for key in ("line", "paragraph", "page"):
        position = fragment.address.get(key)
        if isinstance(position, int):
            if previous.address.get(key) != position - 1:
                return ""
    return previous.text + "\n"


def _same_edition(edition: Edition, namespace: str, code: str, version: str | None) -> bool:
    if (namespace, code) == (edition.namespace, edition.code.upper()):
        return version is None or version == edition.version
    return namespace == edition.namespace == "EASA:AD" and edition.code.upper() == code + (version or "")


def _ad_lists(text: str) -> Iterator[list[re.Match[str]]]:
    members = []
    for match in _AD.finditer(text):
        if members:
            separator = text[members[-1].end():match.start()]
            if not _AD_LIST_JOIN.fullmatch(separator) or _PARAGRAPH_BREAK.search(separator):
                yield members
                members = []
        members.append(match)
    if members:
        yield members


def _ad_references(
    edition: Edition, fragment: Fragment, text: str, offset: int, members: list[re.Match[str]],
) -> Iterator[Reference]:
    first = members[0].start()
    if _NEGATION.search(text, max(0, first - 100), first):
        return
    relation = _AD_RELATION.search(text, max(0, first - 200), first)
    kind, evidence_start, evidence_end = "cites", None, None
    if relation:
        cue = next(word.lower() for word in relation.groups() if word)
        cue_start = relation.start()
        while text[cue_start].isspace():
            cue_start += 1
        condition = _AD_CONDITION.search(text, 0, cue_start)
        trailing = _AD_TRAILING_CONDITION.match(text, members[-1].end())
        alternatives = any(re.search(r"\bor\b", text[left.end():right.start()], re.IGNORECASE)
                           for left, right in zip(members, members[1:]))
        if condition or trailing or alternatives:
            evidence_start = condition.start() if condition else cue_start
            evidence_end = trailing.end() if trailing else members[-1].end()
        elif cue_start >= offset:
            kind = "supersedes" if cue == "supersedure" else cue
            evidence_start = cue_start

    issuer = "EASA" if edition.namespace == "EASA:AD" else None
    for match in members:
        if match["issuer"]:
            issuer = match["issuer"].upper()
        start, end = match.span()
        if start < offset or issuer != "EASA":
            continue
        if match["number_label"] and not relation and not text[text.rfind("\n", 0, start) + 1:start].strip():
            continue
        code = f"{match['year']}-{match['number']}"
        version = match["revision"].upper() if match["revision"] else None
        if match["original"] and version is None:
            version = "issue:original"
        # A revision can cite its own document family without specifying the predecessor's edition.
        same_family_predecessor = kind == "revises" and version is None and edition.version.startswith("R")
        if not same_family_predecessor and _same_edition(edition, "EASA:AD", code, version):
            continue
        quote_start = evidence_start if evidence_start is not None and evidence_start >= offset else start
        yield Reference(kind, text[start:end], "EASA:AD", code, version, _section_key(match["section"]),
                        fragment.locator, quote_start - offset, (evidence_end or end) - offset)


def _extract_fragment(edition: Edition, fragment: Fragment, prefix: str) -> list[Reference]:
    text = prefix + fragment.text
    offset = len(prefix)
    references = []
    recognized_starts = set()

    def add(
        kind: str,
        start: int,
        end: int,
        namespace: str | None = None,
        code: str | None = None,
        version: str | None = None,
        section: str | None = None,
        evidence_start: int | None = None,
    ) -> None:
        if start < offset or _NEGATION.search(text[max(0, start - 100):start]):
            return
        if evidence_start is None:
            evidence_start = start
        else:
            while text[evidence_start].isspace():
                evidence_start += 1
            context = text[max(0, evidence_start - 100):evidence_start]
            if evidence_start < offset or _HYPOTHETICAL.search(context):
                kind, evidence_start = "cites", start
        references.append(Reference(
            kind, text[start:end], namespace, code, version, _section_key(section),
            fragment.locator, evidence_start - offset, end - offset,
        ))

    for members in _ad_lists(text):
        recognized_starts.update(match.start() for match in members)
        references.extend(_ad_references(edition, fragment, text, offset, members))

    for match in _TLD.finditer(text):
        code, version = "ATR72-TLD", match["revision"]
        recognized_starts.add(match.start())
        if not _same_edition(edition, "ATR:TLD", code, version):
            add("cites", *match.span(), "ATR:TLD", code, version)

    for namespace, pattern in _PUBLICATIONS:
        for match in pattern.finditer(text):
            code = match["code"].translate(_NORMALIZE_DASH)
            version = "issue:original" if match["original"] else match["issue"]
            recognized_starts.add(match.start())
            if not _same_edition(edition, namespace, code, version):
                add("cites", *match.span(), namespace, code, version)

    aviation_namespaces = {"EASA:AD", "ATR:TLD", "SAFRAN:SB", "ATR:AOM"}
    russian_namespace = None if edition.namespace in aviation_namespaces else edition.namespace
    for pattern in (_RU_SECTION_FIRST, _RU_DOCUMENT_FIRST, _RU_LETTER_STANDARD, _RU_RELATION):
        for match in pattern.finditer(text):
            code = match["code"].upper().translate(_NORMALIZE_DASH)
            recognized_starts.add(match.start("target"))
            if russian_namespace and _same_edition(edition, russian_namespace, code, match["edition"]):
                continue
            groups = match.groupdict()
            cue = groups.get("assertion") or groups.get("label")
            kind = {"пересматривает": "revises", "заменяет": "supersedes", "взамен": "supersedes"}.get(
                (cue or "").lower(), "cites",
            )
            evidence_start = match.start("cue") if groups.get("cue") else None
            add(kind, *match.span("target"), russian_namespace, code, match["edition"],
                groups.get("section"), evidence_start)

    for pattern in _UNIDENTIFIED:
        for match in pattern.finditer(text):
            start, end = match.span("target")
            if not any(start <= position < end for position in recognized_starts):
                add("cites", start, end)
                recognized_starts.add(start)

    for match in _BASIS.finditer(text):
        target = match["target"].rstrip()
        start, end = match.start("target"), match.start("target") + len(target)
        if _NO_BASIS.search(target) or any(start <= position < end for position in recognized_starts):
            continue
        add("cites", start, end)

    return sorted(dict.fromkeys(references), key=lambda ref: (ref.start_char, ref.end_char, ref.kind))


def extract_references(edition: Edition, fragments: list[Fragment]) -> tuple[Reference, ...]:
    """Return references in source order with half-open character offsets within each fragment."""
    references = []
    previous = None
    for fragment in fragments:
        references.extend(_extract_fragment(edition, fragment, _prefix(previous, fragment)))
        previous = fragment
    return tuple(references)
