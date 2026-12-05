from datetime import date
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
