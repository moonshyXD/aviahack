"""Identify independent requirement clauses while keeping their physical source location."""

import re
from dataclasses import replace

from .document_input import DocumentSection
from .natural import MODEL, PARAMETERS, VARIANT, measured_items, normalized, periodic_parameter, circumstance


_STORAGE = re.compile(r"\b(?:хран(?:ить|ят|ится|ение|ения|ите)|срок\w*\s+хранения)\b", re.I)
_INSPECTION = re.compile(r"\b(?:провер(?:я|к|ить|ьте)|осматр|осмотр|свер(?:к|я)|контрол|периодичност|интервал)\w*", re.I)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|(?<![,.:])\n+(?=[А-ЯЁ])")
_COORDINATION = re.compile(
    r",?\s+(?:а\s+также|а|и)\s+(?=(?:(?:журнал|формуляр|документ)\s+)?(?:проверя|осматр|хран|сверя|копир|очищ|смаз|калибр))", re.I)
_OBJECT = re.compile(r"^Объект(?:\s+(?:контроля|проверки))?\s*[:=]?\s+([^.;]+)[.;]$", re.I)
_GROUP_VARIANT = re.compile(r"^(?:для\s+)?исполнени[еяию]\s*[:№]?\s*([\w-]+)\s*[:.]\s*", re.I)
_CONDITION = re.compile(r"\bесли\s+([^,:.;!?]+)", re.I)
_COMMON_VARIANT = re.compile(
    r"(?:для исполнения ([\w-]+) действуют (?:оба|все) требования|"
    r"(?:оба|все) требования действуют для исполнения ([\w-]+))[.!]?", re.I)
_EXCEPT_VARIANT = re.compile(r",\s*(?:кроме|за исключением) исполнения ([\w-]+)[.!]?\s*$", re.I)


def operation(text: str) -> str:
    if _STORAGE.search(text):
        return "storage"
    for name, pattern in PARAMETERS.items():
        if re.search(r"\b" + pattern, text, re.I):
            return name
    activity = periodic_parameter(text)
    if activity != "interval" or _INSPECTION.search(text):
        return activity
    return ""


def requirement_key(text: str, kind: str) -> str:
    values = [kind, *measured_items(text, kind)]
    for pattern in (VARIANT, MODEL, _CONDITION):
        labels = {normalized(next(value for value in match.groups() if value)) for match in pattern.finditer(text)}
        values.extend(sorted(labels))
    if scope := circumstance(text):
        values.append(normalized(scope))
    return "|".join(values)


def split_requirements(section: DocumentSection) -> tuple[tuple[str, DocumentSection], ...]:
    if section.role not in {"general", "instruction", "exception"} or section.columns:
        return ()
    text = section.text.strip()
    obj, variant, basis = section.object_id, section.variant, section.basis
    condition = scope_quote = ambiguous_variant = ""
    sentences = _SENTENCE.split(text)
    if sentences and (header := _OBJECT.fullmatch(sentences[0])):
        obj = header[1]
        sentences.pop(0)
    for sentence in tuple(sentences):
        if shared := _COMMON_VARIANT.fullmatch(sentence.strip()):
            if scope_quote:
                return ()
            variant = shared[1] or shared[2]
            scope_quote = sentence.strip()
            sentences.remove(sentence)
    if sentences and (scope := _GROUP_VARIANT.match(sentences[0])):
        variant = scope[1]
        scope_quote = scope[0].strip()
        sentences[0] = sentences[0][scope.end():]
    elif sentences and (scope := re.match(r"^Если\s+([^,:;.]+):\s*", sentences[0], re.I)):
        condition, scope_quote = scope[1].strip(), scope[0].strip()
        sentences[0] = sentences[0][scope.end():]
    elif len(sentences) == 1 and _COORDINATION.search(sentences[0]):
        scope = re.match(r"^Для исполнения\s+([\w-]+)[, ]+|^Если\s+([^,;.]+),\s*", sentences[0], re.I)
        if scope:
            scope_quote = scope[0].strip()
            variant, condition = scope[1] or variant, scope[2] or condition
            sentences[0] = sentences[0][scope.end():]
        elif qualifier := circumstance(sentences[0]):
            condition = scope_quote = qualifier
            sentences[0] = sentences[0][len(qualifier):].lstrip(" ,:")
    if sentences and re.match(r"^Основание\s*:", sentences[-1], re.I):
        basis = sentences.pop()
    pieces = []
    for sentence in sentences:
        if not sentence.strip():
            continue
        exclusion = _EXCEPT_VARIANT.search(sentence)
        if exclusion and _COORDINATION.search(sentence[:exclusion.start()]):
            if len(sentences) != 1 or scope_quote:
                return ()
            scope_quote = sentence
            ambiguous_variant = normalized(exclusion[1])
            sentence = sentence[:exclusion.start()]
        coordinated = _COORDINATION.split(sentence)
        if not operation(coordinated[0]):
            coordinated = [sentence]
        if len(coordinated) > 1 and (_CONDITION.search(sentence) or VARIANT.search(sentence)):
            return ()
        pieces.extend(coordinated)
    if len(pieces) < 2:
        return ()
    parts = []
    for piece in pieces:
        kind = operation(piece)
        if not kind:
            return ()
        key = requirement_key((scope_quote if not ambiguous_variant else "") + " " + piece, kind)
        entry = replace(section.entry, scope_quote=scope_quote)
        parts.append((key, replace(section, entry=entry, text=piece, object_id=obj, variant=variant,
                                   basis=basis, condition=condition, ambiguous_variant=ambiguous_variant)))
    keys = [key for key, _ in parts]
    parts = [(key if keys.count(key) == 1 else key + "|" + normalized(part.text), part)
             for key, part in parts]
    if len({key for key, _ in parts}) != len(parts):
        return ()
    return tuple(parts)
