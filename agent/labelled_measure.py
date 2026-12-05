"""Read a single explicitly labelled scalar without broadening its applicability."""

import re
from dataclasses import replace

from .domain import Claim

_GROUPED = re.compile(r"(?<![\w.,])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?!\d)")
_EMPHASIS = re.compile(r"(\*\*|__)(?=\S)([^\n]+?)(?<=\S)\1")
_ASSIGN = re.compile(r"\s+[—–-]\s+|:\s+|\s+(?:составляет|равна|равен|равно)\s+", re.I)
_LABEL = re.compile(r"[а-яё][а-яё-]*(?:\s+[\w-]+){1,14}", re.I)
_BOUND = re.compile(r"^(минимальн\w*|максимальн\w*|предельн\w*)\s+", re.I)
_VALUE_BOUND = re.compile(r"^(не более|не менее|менее|более|ровно)\s+", re.I)
_OP = {"не более": "le", "не менее": "ge", "менее": "lt", "более": "gt", "ровно": "eq"}
_QUALIFIED = re.compile(r"\b(?:если|при|кроме|за исключением|только|не|или|либо)\b", re.I)


def reading(text):
    text = _EMPHASIS.sub(r"\2", text)
    return _GROUPED.sub(lambda match: "".join(match[0].split()), text).strip()


def labelled_measure(section, quantity, normalize):
    # A title alone cannot attest that a number applies to it. Require a single
    # scalar paragraph, with either the same explicit label or only the value.
    heading = reading(section.clause_heading)
    text = reading(section.text)
    parts = _ASSIGN.split(text, maxsplit=1)
    if len(parts) == 1 and not re.match(r"^(?:\d|не более\b|не менее\b)", text, re.I):
        return None
    if not heading and (len(parts) != 2 or not _LABEL.fullmatch(parts[0]) or not quantity.search(parts[1])):
        return None
    label, rhs = parts if len(parts) == 2 else (heading, text)
    semantic_heading = re.split(r"\s*[,;(]\s*(?=кроме\b|за исключением\b|при\b|если\b|только\b|для\b)", heading,
                                maxsplit=1, flags=re.I)[0].strip()
    bare_value = len(parts) == 1
    if bare_value:
        label = semantic_heading
    same_label = not heading or normalize(label) == normalize(semantic_heading)
    role = section.role
    contexts = section.context_sections if (section.condition or bare_value or not same_label) else ()
    incomplete = Claim("instruction" if role == "instruction" else "unknown", quote=section.text,
                       parameter="unknown", condition=section.condition, context_sections=contexts)
    rhs = re.sub(r"[.]\s+Требование обязательное[.]?$", "", rhs, flags=re.I).rstrip(".").strip()
    bound = _BOUND.match(label)
    name = normalize(label[bound.end():] if bound else label)
    metric, _, subject = name.partition(" ")
    op = ("ge" if bound[1].casefold().startswith("мин") else "le") if bound else "eq"
    if re.match(r"^(?:допустим|предельн)\w*\b", label, re.I):
        op = "unknown"
    if stated := _VALUE_BOUND.match(rhs):
        value_op = _OP[stated[1].casefold()]
        if bound and op not in ("unknown", value_op):
            return incomplete
        op = value_op
        rhs = rhs[stated.end():]
    match = quantity.fullmatch(rhs)
    if not match:
        # Flat prose may contain a reference or another supported construction.
        return incomplete if heading else None
    amount = match["number"].replace(",", ".")
    if not same_label or _QUALIFIED.search(label):
        return replace(incomplete, amount=amount, unit=match.lastgroup, operator=op)
    if not subject or not _LABEL.fullmatch(label) or not re.search(r"[а-яёa-z]", subject, re.I):
        named = metric if re.fullmatch(r"[а-яё]+", name, re.I) else "unknown"
        return replace(incomplete, parameter=named, amount=amount, unit=match.lastgroup, operator=op)
    parameter = "interval" if metric in {"периодичность", "интервал"} else metric
    # Keep the entire grounded object phrase, including capacity and operating scope.
    obj = normalize(section.object_id) + " / " + subject if section.object_id else subject
    return Claim(role, obj, section.variant, quote=section.text, parameter=parameter,
                 amount=amount, unit=match.lastgroup, operator=op,
                 priority=section.priority, condition=section.condition, context_sections=contexts,
                 limit_wording=normalize(label) if op == "unknown" else "")
