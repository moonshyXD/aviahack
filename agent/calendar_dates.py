from datetime import date, timedelta
import re


_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
DATE_TOKEN = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\s+(?:" + "|".join(_MONTHS) + r")\s+\d{4})"


def parse_date(value: str) -> date:
    value = value.strip().casefold()
    if " " in value:
        day, month, year = value.split()
        return date(int(year), _MONTHS.index(month) + 1, int(day))
    if "." in value:
        day, month, year = map(int, value.split("."))
        return date(year, month, day)
    return date.fromisoformat(value)


def single_date(text: str) -> tuple[date, int] | None:
    matches = list(re.finditer(r"(?<!\d)" + DATE_TOKEN + r"(?!\d)", text, re.I))
    if len(matches) != 1:
        return None
    try:
        return parse_date(matches[0][0]), matches[0].start()
    except ValueError:
        return None

_ORDINALS = {"первый": 1, "второй": 2, "третий": 3, "четвертый": 4, "пятый": 5,
             "шестой": 6, "седьмой": 7, "восьмой": 8, "девятый": 9, "десятый": 10}


def action_deadline(text: str) -> tuple[date, str] | None:
    """Distinguish a dated submission from the date printed on the submitted item."""
    text = text.casefold().replace("ё", "е")
    if not re.search(r"\b(?:переда|передай|направ|представ|предостав|заверш|сдать|сда[ют]|выполн|срок|принима|примите)", text):
        return None
    dates = list(re.finditer(DATE_TOKEN, text))
    if not dates:
        return None
    first = dates[0]
    dated_object = re.search(r"\bот\s*$", text[:first.start()])
    if dated_object and len(dates) == 1:
        offset = re.search(r"\bпо (\d+)(?:-й)? календарный день включительно|\bпо ([а-я]+) календарный день включительно", text)
        if not (offset and "со следующего дня" in text):
            return None
        days = int(offset[1]) if offset[1] else _ORDINALS.get(offset[2])
        if days is None or not 1 <= days <= 3660:
            return None
        return parse_date(first[0]) + timedelta(days=days), "le"
    if len(dates) != (2 if dated_object else 1):
        return None
    selected = dates[-1]
    prefix = text[:selected.start()]
    if re.search(r"(?:не позднее|не позже|по)\s*$", prefix):
        op = "le"
    elif re.search(r"\bдо\s*$", prefix):
        op = "le" if re.match(r"(?:\s+год[ауы]?)?\s+включительно", text[selected.end():]) else "lt"
    elif re.search(r"(?:не ранее|не раньше|начиная с|\bс)\s*$", prefix):
        op = "ge"
    elif re.search(r"\b(?:позже|после)\s*$", prefix):
        op = "gt"
    elif re.search(r"\b(?:раньше|ранее)\s*$", prefix):
        op = "lt"
    else:
        op = "eq"
    return parse_date(selected[0]), op
