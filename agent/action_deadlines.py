"""Read one action and its maximum elapsed time from a cited directive clause."""
from dataclasses import dataclass
import re
from .domain import AD_ACTION_DEADLINE


# The anchor is part of the requirement identity. Other starting events cannot
# be compared to entry into force, even when both deadlines use months.
MMEL_ACTION = "внедрить инструкции MMEL, уведомить экипажи и применять инструкции при эксплуатации"
EN_WORDS = "one two three four five six seven eight nine ten eleven twelve".split()
RU_WORDS = "одного двух трех четырех пяти шести семи восьми девяти десяти одиннадцати двенадцати".split()
NUMBERS = {word: str(index) for words in (EN_WORDS, RU_WORDS) for index, word in enumerate(words, 1)}
NUMBER = r"(?:[0-9]{1,6}|" + "|".join(NUMBERS) + ")"
EN_TIME = (r"(?:within|no later than) (?P<n>" + NUMBER + r") (?P<u>months?|days?) "
           r"(?:after|from) (?:the effective date of this (?:AD|directive)|this (?:AD|directive) becomes effective)")
RU_TIME = (r"(?:в течение|не позднее чем через) (?P<n>" + NUMBER + r") (?P<u>месяц(?:а|ев)?|день|дня|дней) "
           r"(?:после вступления (?:этой |настоящей )?директивы в силу|со дня вступления (?:этой |настоящей )?директивы в силу)")
FORMS = tuple(re.compile(shape, re.I) for time in (EN_TIME, RU_TIME) for shape in (
    time + r"\s*[,]?\s+(?P<action>.+)", r"(?P<action>.+?),?\s+" + time,
))
MMEL_EN = re.compile(
    r"(?:implement|apply) the instructions (?:of|for) the MMEL items(?:,? as defined in this AD)?,? "
    r"(?:inform|notify) all flight crews,? and (?:thereafter|then),? operate the (?:aeroplane|aircraft) accordingly", re.I)
MMEL_RU = re.compile(
    r"(?:внедрить|внедрите|применить|примените) инструкции (?:по пунктам|пунктов) MMEL,? "
    r"(?:уведомить|уведомите|проинформировать|проинформируйте) все (?:летные )?экипажи,? и "
    r"(?:далее|затем) (?:эксплуатировать|эксплуатируйте) (?:самолет|воздушное судно) "
    r"(?:в соответствии с ними|соответствующим образом)", re.I)
# For an unfamiliar object, preserve its full name. Only an unqualified
# verb/object phrase can use literal matching. Never discard an exception.
VERBS = {
    "проверить": ("check", "проверить", "проверьте"),
    "осмотреть": ("inspect", "осмотреть", "осмотрите"),
    "заменить": ("replace", "заменить", "замените"),
    "установить": ("install", "установить", "установите"),
    "обновить": ("update", "обновить", "обновите"),
    "зарегистрировать": ("record", "зарегистрировать", "зарегистрируйте"),
}
VERB_NAMES = {word: action for action, words in VERBS.items() for word in words}
SIMPLE = re.compile(r"(?P<verb>" + "|".join(VERB_NAMES) + r") (?:the )?(?P<object>[\w-]+(?: [\w-]+){0,7})")
QUALIFIER = re.compile(r"\b(?:not|except|unless|if|when|before|after|within|only|or|and|by|for|subject|"
                       r"не|кроме|если|при|после|до|через|или|и|для|только)\b", re.I)


@dataclass(frozen=True)
class ActionDeadline:
    action: str
    amount: str
    unit: str

    @property
    def parameter(self):
        return AD_ACTION_DEADLINE + self.action


def parse_action_deadline(text: str) -> ActionDeadline | None:
    wording = " ".join(text.split()).casefold().replace("ё", "е").removesuffix(".")
    for form in FORMS:
        match = form.fullmatch(wording)
        if match:
            break
    else:
        return None
    action = match["action"]
    if MMEL_EN.fullmatch(action) or MMEL_RU.fullmatch(action):
        action = MMEL_ACTION
    else:
        simple = SIMPLE.fullmatch(action)
        if not simple or QUALIFIER.search(action) or re.search(r"\bAMP\b|maintenance program", action, re.I):
            return None
        action = VERB_NAMES[simple["verb"]] + " " + simple["object"]
    amount = NUMBERS.get(match["n"], match["n"])
    unit = "calendar_month" if match["u"].startswith(("month", "месяц")) else "day"
    return ActionDeadline(action, amount, unit)
