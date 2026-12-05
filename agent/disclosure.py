"""Approved technical phrases for export and external processing. Unknown text stays local."""
import re
from functools import lru_cache
from pathlib import Path

DOC_PATTERN = r"(?:[DIRPAGNS][0-9]{0,4}|doc_[0-9]{1,4}_(?:СТО|И|ФАП|РЭ)|EASA AD (?:19|20)[0-9]{2}-[0-9]{4})"
DOC = re.compile(DOC_PATTERN, re.I | re.ASCII)
SECTION = re.compile(r"(?:[0-9]{1,3}(?:\.[0-9]{1,3}){0,3}|page-[0-9]{1,3}(?:-p[0-9]{1,2}(?:\.[0-9]{1,2})?)?(?:-b[0-9]{1,3})?|@edition|edition|heading)", re.ASCII)
OBJECTS = frozenset(("вал вала болт датчик журнал кедр лира полка маяк лист опись рама лента нить ротор ротора "
                     "печь шасси").split()) | {"узел шасси", "узла шасси", "atr 72", "atr 42", "sensor", "x", "узел x"}
_OBJECT = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(o) for o in sorted(OBJECTS, key=len, reverse=True)) + r")(?!\w)", re.I)
_DOC_IN_TEXT = re.compile(r"(?<!\w)(?:" + DOC_PATTERN + r")(?!\w)", re.I)
# Slots are bounded technical quantities, never an arbitrary number or arbitrary word.
_UNITS = (r"месяц(?:а|ев)?|мес|сут(?:ок|ки)?|день|дня|дней|год(?:а)?|лет|минут|час(?:ов|а)?|цикл(?:ов)?|"
          r"шт|мм|см|м|кг|г|бар|мпа|мин|ч|%|days?|months?|hours?|cycles?")
_VALUE = re.compile(rf"(?<![\w.,])[0-9]{{1,4}}(?:[.,][0-9]{{1,2}})?(?=\s*(?:{_UNITS})(?!\w))", re.I)


def _template(text):
    text = " ".join(text.lower().split())
    text = _DOC_IN_TEXT.sub("{doc}", text)
    text = _OBJECT.sub("{object}", text)
    text = re.sub(r"(?<=п\. )[0-9]{1,3}(?:\.[0-9]{1,3}){0,3}(?![.\w][0-9])", "{section}", text)
    return _VALUE.sub("{value}", text)


@lru_cache(maxsize=1)
def _templates():
    phrases = Path(__file__).with_name("disclosure_phrases.txt").read_text(encoding="utf-8").splitlines()
    return {_template(phrase) for phrase in phrases if phrase}


def technical_text(value):
    """Release the original only if every sentence matches an approved technical phrase."""
    if not isinstance(value, str) or not value or len(value) > 16000:
        return None
    if any((c.isspace() and c not in " \t\r\n") or c in "{}" for c in value):
        return None
    # Sentence breaks apply on both sides, so periods cannot open an arbitrary suffix.
    normalized = _template(value.strip())
    if normalized in _templates():
        return value
    sentences = re.split(r"(?<=[.!?])\s+", normalized)
    return value if all(sentence in _templates() for sentence in sentences) else None
