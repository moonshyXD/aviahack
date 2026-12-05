"""Finite choices, proportions and explicit elapsed-time conditions in source clauses."""
from datetime import datetime, timedelta
import re
from fractions import Fraction

from .calendar_dates import DATE_TOKEN, parse_date


_COLOURS = r"бел|син|красн|ж[ёе]лт|зел[ёе]н|ч[ёе]рн|сер|голуб"
_TIMESTAMP = re.compile(rf"({DATE_TOKEN})(?:\s+года)?\s+в\s+(\d{{1,2}}):(\d{{2}})\s+UTC\b", re.I)


def proportions(text):
    share = re.search(rf"\b({_COLOURS})(?:ими|ыми)\s+должны быть ровно\s+(\d+(?:[.,]\d+)?)\s*(?:%|процент\w*)\s+всех\s+([а-яё]+)", text, re.I)
    parts = re.search(rf"\bиз\s+(\d+)\s+([а-яё]+)\.\s*Из них\s+\w+\s+ровно\s+(\d+)\s+({_COLOURS})(?:их|ых)\b", text, re.I)
    if share:
        color, amount, item = share.groups()
    elif parts:
        total, item, count, color = parts.groups()
        if len(total) > 18 or len(count) > 18 or int(total) == 0 or int(count) > int(total):
            return None
        amount = str(Fraction(100 * int(count), int(total)))
    else:
        return None
    return dict(parameter=f"share:{item.lower()}:{color.lower()}", amount=amount, operator="eq", unit="percent")


def elapsed(text):
    start = re.search(r"после начала\s+([а-яё-]+)", text, re.I)
    rule = re.search(r"не\s+(раньше|позже)\s+чем через\s+(\d+)\s+час\w*", text, re.I)
    if start and rule:
        return dict(parameter="elapsed:" + start[1].lower(), amount=rule[2], unit="h",
                    operator="ge" if rule[1].lower() == "раньше" else "le")
    start = re.search(r"с началом\s+([а-яё-]+)", text, re.I)
    stamps = _TIMESTAMP.findall(text)
    if start and len(stamps) == 2:
        try:
            a, b = [datetime.combine(parse_date(day), datetime.min.time()).replace(hour=int(h), minute=int(m))
                    for day, h, m in stamps]
        except ValueError:
            return None
        return dict(parameter="elapsed:" + start[1].lower(), amount=str((b-a) // timedelta(minutes=1)),
                    unit="min", operator="eq")
    return None


def placement_or_action(text):
    edge = re.search(r"(?:крепят\s+только\s+к|закрепите\s+.+?\s+на)\s+(лев|прав|верхн|нижн)\w*\s+(кромк|сторон)\w*\s+([а-яё-]+)", text, re.I)
    if edge and not re.search(r"\bне\s+$", text[:edge.start()], re.I):
        return dict(parameter="choice:" + " ".join(edge.groups()[1:]).lower(), amount=edge[1].lower())
    optional = re.search(r"вкладывать\s+([а-яё]+)\s+в\s+([а-яё]+)\s+разрешается по желанию", text, re.I)
    omit = re.search(r"([а-яё]+)\s+можно упаковать без\s+([а-яё]+)", text, re.I)
    if optional or omit:
        item, container = optional.groups() if optional else omit.groups()[::-1]
        item = re.sub(r"[уиы]$", "", item.lower())
        return dict(parameter=f"modality:вложение {item} {container.lower()}", amount="optional")
    fasten = re.search(r"\b(запрещено\s+скреплять|скрепите)\s+([^.;]+)", text, re.I)
    if fasten and not re.search(r"\bне\s+$", text[:fasten.start()], re.I):
        return dict(parameter="modality:скрепить " + fasten[2].lower(),
                    amount="must_not" if fasten[1].lower().startswith("запрещено") else "must")
    return None
