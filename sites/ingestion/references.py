"""Extract explicit references from the text retained in source fragments."""

from dataclasses import dataclass
import re

from ingestion.domain import Edition, Fragment


REFERENCE_EXTRACTOR_VERSION = "explicit-references-v2"

_DASH = r"[-‐‑–]"
_SECTION = r"[0-9]+(?:\.[0-9]+)*(?:\([a-z0-9]+\))?"
_SECTION_LABEL = r"(?:п(?:ункт\w*)?\.?|(?:sub)?paragraphs?|sec(?:tion)?\.?)"
_SECTION_SUFFIX = rf"(?:\s*[,;]\s*{_SECTION_LABEL}\s*\(?(?P<section>{_SECTION})\)?)?"
_AD = re.compile(
    rf"\b(?P<issuer>EASA\s+)?(?:AD|Airworthiness\s+Directive)\s+"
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
_OTHER_AD_ISSUER = re.compile(r"\b(?:FAA|DGAC|TCCA|CASA|UK\s+CAA|ANAC|foreign)\s+$", re.IGNORECASE)
_TLD = re.compile(
    rf"\bATR\s*{_DASH}?\s*72(?:\s+|{_DASH})"
    r"(?:TLD|Time\s+Limits\s+Document(?:\s*\(TLD\))?)"
    r"\s+(?:at\s+)?rev(?:ision|\.)?\s*[:№]?\s*(?P<revision>[0-9]+)\b",
    re.IGNORECASE,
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
    r"neither|не\s+(?:см\.|согласно|в\s+соответствии\s+со?|ссыла\w*\s+на|применя\w*|"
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
    return previous.text[-200:] + "\n"


def _same_edition(edition: Edition, namespace: str, code: str, version: str | None) -> bool:
    if (namespace, code) == (edition.namespace, edition.code.upper()):
        return version is None or version == edition.version
    return namespace == "EASA:AD" and edition.code.upper() == code + (version or "")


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

    for match in _AD.finditer(text):
        context_start = max(0, match.start() - 200)
        context = text[context_start:match.start()]
        if not match["issuer"] and (edition.namespace != "EASA:AD" or _OTHER_AD_ISSUER.search(context)):
            continue
        code = f"{match['year']}-{match['number']}"
        version = match["revision"].upper() if match["revision"] else None
        if match["original"] and version is None:
            version = "issue:original"
        relation = _AD_RELATION.search(context)
        cue = next((value.lower() for value in relation.groups() if value), None) if relation else None
        kind = "supersedes" if cue == "supersedure" else cue or "cites"
        recognized_starts.add(match.start())
        if match["number_label"] and relation is None and not context.rsplit("\n", 1)[-1].strip():
            continue
        # A revision can cite its own document family without specifying the predecessor's edition.
        same_family_predecessor = kind == "revises" and version is None and edition.version.startswith("R")
        if not same_family_predecessor and _same_edition(edition, "EASA:AD", code, version):
            continue
        evidence_start = context_start + relation.start() if relation else None
        add(kind, *match.span(), "EASA:AD", code, version, match["section"], evidence_start)

    for match in _TLD.finditer(text):
        code, version = "ATR72-TLD", match["revision"]
        recognized_starts.add(match.start())
        if not _same_edition(edition, "ATR:TLD", code, version):
            add("cites", *match.span(), "ATR:TLD", code, version)

    russian_namespace = edition.namespace if edition.namespace not in {"EASA:AD", "ATR:TLD"} else None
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

    return sorted(set(references), key=lambda ref: (ref.start_char, ref.end_char, ref.kind))


def extract_references(edition: Edition, fragments: list[Fragment]) -> tuple[Reference, ...]:
    """Return references in source order with half-open character offsets within each fragment."""
    references = []
    previous = None
    for fragment in fragments:
        references.extend(_extract_fragment(edition, fragment, _prefix(previous, fragment)))
        previous = fragment
    return tuple(references)
