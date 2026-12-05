"""Conservative Russian requirement extraction, independent of comparison rules."""

import re

from .document_input import CODE, VERSION, DocumentSection
from .domain import Claim
from .labelled_measure import labelled_measure
from .text_values import elapsed, placement_or_action, proportions
from .calendar_dates import DATE_TOKEN, action_deadline

UNITS = {
    "calendar_month": r"(?:календарн\w*\s+)?месяц(?:а|ев)?|мес\.?",
    "year": r"лет|год(?:а)?", "h": r"час(?:а|ов)?|ч\.?",
    "tick": r"такт(?:а|ов)?", "ms": r"миллисекунд(?:а|ы|у)?|мс", "s": r"секунд(?:а|ы|у)?|сек\.?", "ml": r"мл|миллилитр(?:а|ов)?", "l": r"л|литр(?:а|ов)?",
    "min": r"минут(?:а|ы|у)?|мин\.?", "mm": r"мм|миллиметр(?:а|ов)?",
    "cm": r"см|сантиметр(?:а|ов)?", "m": r"м|метр(?:а|ов)?",
    "kg": r"кг|килограмм(?:а|ов)?", "g": r"г|грамм(?:а|ов)?",
}
NUMBER_WORDS = {
    "полтора": "1.5", "полторы": "1.5", "четверть": "0.25", "четверти": "0.25",
    "один": "1", "одна": "1", "одну": "1", "одного": "1", "одной": "1",
    "два": "2", "две": "2", "двух": "2", "три": "3", "трех": "3", "трёх": "3",
    "четыре": "4", "четырех": "4", "четырёх": "4", "пять": "5", "пяти": "5",
    "шесть": "6", "шести": "6", "семь": "7",
    "восемь": "8", "девять": "9", "десять": "10", "двенадцать": "12", "двенадцати": "12",
}
MONTH_STEMS = {
    "одно": "1", "двух": "2", "трех": "3", "четырех": "4", "пяти": "5", "шести": "6",
    "семи": "7", "восьми": "8", "девяти": "9", "десяти": "10", "одиннадцати": "11", "двенадцати": "12",
}
MONTH_ADJECTIVE = re.compile(
    r"(?<![\w.,-])(?P<stem>" + "|".join(MONTH_STEMS).replace("е", "[её]") + r"|\d+(?=-))"
    r"-?месячн(?:ый|ая|ое|ые|ого|ой|ому|ым|ом|ую|ых|ыми)\b", re.I,
)
PERIOD_NOUN = r"(?:интервал|период|срок|перерыв)\w*"
CHECK_PERIOD_NOUN = r"(?:интервал\s+между\s+(?:двумя\s+)?(?:последовательными\s+)?проверками|периодичность\s+проверки)"
PERIOD_BEFORE = re.compile(
    rf"\b(?:{CHECK_PERIOD_NOUN}|{PERIOD_NOUN}(?:\s+(?:проверки|контроля|хранения))?)"
    r"\s*(?:(?:составляет|равен|равна|[—–:-])\s*)?$", re.I)
PERIOD_AFTER = re.compile(r"\s+" + PERIOD_NOUN, re.I)
QUANTITY = re.compile(
    r"(?<![\w.,])(?P<number>\d+(?:[.,]\d+)?|" + "|".join(NUMBER_WORDS) + r")\s*(?:"
    + "|".join(f"(?P<{unit}>{pattern})" for unit, pattern in UNITS.items())
    + r")(?!\w)", re.I,
)
LABELLED_UNITS = {**UNITS, "kmh": r"км/ч", "mps": r"м/с", "count": r"раз(?:а)?"}
LABELLED_QUANTITY = re.compile(r"(?P<number>\d+(?:[.,]\d+)?)\s*(?:" +
                              "|".join(f"(?P<{unit}>{pattern})" for unit, pattern in LABELLED_UNITS.items()) + ")", re.I)
COUNT_NOUNS = {
    "ячейка": r"яч(?:ейк[ауи]|еек)", "образец": r"образ(?:ец|ца|цов)", "экземпляр": r"экземпляр(?:а|ов)?",
    "страница": r"страниц(?:а|ы|у)?", "элемент": r"элемент(?:а|ов)?",
    "отметка": r"отмет(?:ка|ки|ок|ку)", "лист": r"лист(?:а|ов)?",
    "открытка": r"открыт(?:ка|ки|ок|ку)", "карточка": r"карточ(?:ка|ки|ек|ку)",
}
ITEM_COUNT = re.compile(
    r"(?<![\w.,])(?P<number>\d+|" + "|".join(NUMBER_WORDS) + r")\s+"
    + r"(?:(?P<modifier>[а-яё-]+?)(?:ых|их|ые|ие|ую|юю|ая|яя)\s+)?"
    + "(?:" + "|".join(f"(?P<{key}>{pattern})" for key, pattern in COUNT_NOUNS.items()) + r")\b", re.I)
CONTENT_FIELD = r"(?:код|номер|дат[ау]|идентификатор|наименование)\s+[\w-]+"
CONTAINS_FIELD = re.compile(r"(?P<form>[а-яё][\w -]+?)\s+(?P<policy>обязательно|может|долж\w*)?\s*"
                            r"(?:содержит|содержать|включает)\s+(?P<field>" + CONTENT_FIELD + r")[.!]?", re.I)
INCLUDE_FIELD = re.compile(r"в\s+(?P<form>[а-яё][\w -]+?)\s+"
                           r"(?:включайте|укажите|внесите)\s+(?P<field>" + CONTENT_FIELD + r")[.!]?", re.I)
CALENDAR_RATE = re.compile(
    r"\b(?P<month>ежемесячно|раз\s+в\s+месяц)|\b(?P<quarter>ежеквартально|раз\s+в\s+квартал)|"
    r"\b(?P<half>раз\s+в\s+полгода|каждые\s+полгода)|\b(?P<year>ежегодно|раз\s+в\s+год)\b", re.I)
PARAMETERS = {
    "задержка": r"задержк", "выдержка": r"выдержк", "объём": r"об[ъь][её]м",
    "зазор": r"зазор", "толщина": r"толщин", "диаметр": r"диаметр",
    "длина": r"длин(?:[ауые]|ой|ою)", "высота": r"высот", "ширина": r"ширин",
    "масса": r"масс[ауые]", "вес": r"вес(?:а|ом|\b)", "люфт": r"люфт",
}
INTERVAL_WORD = re.compile(r"\b(?:периодичност|периодичн|интервал|кажд|ежегодн|провер|осмотр|контрол|провод|выполня|обслужив|замен|меня|наработк|реже|чаще|раз[а]?\s+в|через)\w*", re.I)
ACTIVITIES = {"обновления": r"\bобновл?\w*", "копирования": r"\bкопир\w*", "очистки": r"\bочищ\w*|\bочист\w*",
              "смазки": r"\bсмаз\w*", "калибровки": r"\bкалибр\w*"}


def periodic_parameter(text: str) -> str:
    for action, pattern in ACTIVITIES.items():
        if re.search(pattern, text, re.I):
            return "interval:" + action
    return "interval"


def circumstance(text: str) -> str:
    match = re.match(r"^при\s+([^,:;.]+?)(?=\s*[,:]|\s+(?:(?:журнал|реестр|формуляр|документ)\b|"
                     r"хран(?:ят|ить)|проверя\w*|осматр\w*|копиру\w*))", text, re.I)
    return match[0].strip() if match else ""


BOUNDS = {
    "le": r"не\s+(?:долж\w*\s+)?(?:быть\s+)?(?:превыш\w*|более|больше|выше|позднее|реже)|максим(?:ум|альн\w*)|не\s+дольше|≤|<=",
    "ge": r"не\s+(?:долж\w*\s+)?(?:быть\s+)?(?:менее|меньше|ниже|ранее|чаще)|миним(?:ум|альн\w*)|≥|>=",
    "lt": r"менее|меньше|ниже|<",
    "gt": r"более|больше|выше|превышает|>",
}
TERM = re.compile(r"(?:(?:под\s+)?термин(?:ом)?\s+)?[«\"]([^»\"]+)[»\"]\s*(?:означает|обозначает|понимается(?:\s+как)?|[—–:-])\s*(.+)", re.I)
MODALS = {
    "must_not": r"запрещ(?:ен[оаы]?|ается)|не\s+(?:допускается|разрешается|долж\w*)",
    "optional": r"не\s+(?:требуется|обязательно)|необязател(?:ьн[оаы]|ен)",
    "may": r"разреш(?:ено|ается)|допускается|можно|вправе",
    "must": r"долж(?:ен|на|но|ны)|необходимо|обязан\w*|следует|требуется|обязател(?:ьн[оаы]|ен)",
}
REFERENCE = re.compile(
    r"\b(?:(?i:регламент\w*|стандарт\w*|протокол\w*|норматив\w*|приложени\w*|дополнени\w*|инструкци\w*|документ\w*|"
    r"согласно|применять|использовать|руководствоваться|на\s+основании|в\s+соответствии\s+с|ссылк\w*\s+на))\s*[:№]?\s*"
    r"(?P<id>ГОСТ(?:\s+Р)?\s+\d+(?:[.\-]\d+)*|[«\"][^»\"\n]+[»\"]|"
    + CODE + r"|[A-ZА-ЯЁ]{1,6}(?![\w-]))"
)
OBJECT_NOUNS = {
    "насос": r"насос[а-я]*", "фильтр": r"фильтр[а-я]*", "клапан": r"клапан[а-я]*",
    "датчик": r"датчик[а-я]*", "узел": r"уз(?:ел|ла|лу|ле|лом|лы|лов)",
    "привод": r"привод(?:а|у|е|ом|ы|ов)?", "агрегат": r"агрегат[а-я]*",
    "блок": r"блок(?:а|у|е|ом|и|ов)?", "опора": r"опор[а-я]*",
    "изделие": r"издели[еяйюя]+", "модуль": r"модул[ьяею]+",
    "система": r"систем[а-я]*", "подшипник": r"подшипник[а-я]*",
    "журнал": r"журнал(?:а|у|е|ом|ы|ов)?",
}
MODEL_ID = re.compile(r"(?<![\w-])(" + CODE + r"|[A-ZА-ЯЁ]\d*)(?![\w-])")
VARIANT = re.compile(r"\b(?:исполнени[еяию]|модификаци[яию]|вариант(?:а|е)?)\b\s*[:№]?\s*[«\"]?([\w-]+)", re.I)


def normalized(text: str) -> str:
    return " ".join(text.casefold().replace("ё", "е").strip(" .«»\"").split())


def variant_name(token: str) -> str:
    value = normalized(token)
    if re.fullmatch(r"[?—–-]+|н/?д|нет данных|не(?:извест\w*|определ\w*)|утрачен\w*|"
                    r"не\s+(?:указан\w*|определ\w*|установлен\w*|задан\w*|извест\w*)", value):
        return ""
    return value


def object_name(text: str) -> str:
    identifier = MODEL_ID.search(text)
    if identifier:
        return normalized(identifier[1])
    return normalized(text)


def identify_scope(text: str, section: DocumentSection) -> tuple[str, str]:
    variant_match = VARIANT.search(text) or VARIANT.search(section.heading)
    token = variant_match[1] if variant_match else section.variant
    variant = variant_name(token)
    if variant_match and not (len(token) == 1 and token.isupper()) and variant in {
        "на", "не", "для", "в", "при", "по", "без", "и", "с", "от", "под",
        "неизвестно", "неизвестен", "неизвестна", "утрачено",
    }:
        variant = ""
    explicit = re.search(r"\bобъект(?:\s+(?:контроля|проверки))?\s*[:=]?\s+([^.;\n]+)", text, re.I)
    if explicit:
        return object_name(explicit[1]), variant
    obj = noun_scope(text)
    if obj is None:
        return "", variant
    inherited = object_name(section.object_id) if section.object_id else noun_scope(section.heading)
    if obj and (not inherited or MODEL_ID.fullmatch(obj.upper())):
        return obj, variant
    return inherited or obj or "", variant


def noun_scope(text: str) -> str | None:
    nouns = set()
    codes = set()
    for noun, pattern in OBJECT_NOUNS.items():
        for match in re.finditer(rf"\b{pattern}\b", text, re.I):
            code = MODEL_ID.match(text[match.end():].lstrip(" «\"№"))
            if code:
                codes.add(normalized(code[1]))
            nouns.add(noun)
    if codes:
        return next(iter(codes)) if len(codes) == 1 else None
    return next(iter(nouns)) if len(nouns) == 1 else ""


def explicit_references(text: str) -> tuple[tuple[str, ...], str]:
    matches = list(REFERENCE.finditer(text))
    if not matches:
        return (), ""
    ids = tuple(dict.fromkeys(match["id"].strip("«»\"") for match in matches))
    versions = set()
    for i, match in enumerate(matches):
        if match["id"].strip("«»\"") != ids[0]:
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        following = re.sub(r"^[\s,(]*(?:(?:в|от)\s+)?", "", text[match.end():end], flags=re.I)
        selected = VERSION.match(following)
        if selected:
            versions.add(selected[1])
    return ids, next(iter(versions)) if len(versions) == 1 else ""


def numeric_requirement(text: str, match: re.Match, amount: str, unit: str, durations: tuple[str, ...],
                        parameter: str = "") -> dict[str, str] | None:
    prefix = re.split(r"(?<=[.!?;])\s+", text[:match.start()])[-1]
    inclusive = re.search(r"\bдо\s*$", prefix, re.I) and re.match(r"\s+включительно", text[match.end():], re.I)
    if not inclusive and re.search(r"(?:[\d.,]+\s*[-–—±]|\bот|\bдо|[±~–−-]|приблизительно|около|порядка)\s*$", prefix, re.I):
        return None
    if re.search(r"\b(?:двадцать|тридцать|сорок|сто|запрещ\w*|не допускается)\b", prefix, re.I):
        return None
    if re.search(r"\b[2-9]\d*\s+раз(?:а)?\s+в\s*$", prefix, re.I) or re.match(r"\s*(?:±|\+/-|/)", text[match.end():]):
        return None
    names = [parameter] if parameter else [name for name, pattern in PARAMETERS.items() if re.search(r"\b" + pattern, text, re.I)]
    if not names and unit in {"l", "ml"} and re.search(r"\b(?:налей|налив|влей|влив|отмер)\w*", text, re.I):
        names = ["объём"]
    if unit in {"year", "calendar_month", "h", "min", "s"} and not names:
        names.extend(durations)
        explicit_interval = re.search(r"\b(?:периодичност|интервал)\w*\s+(?:контрол|проверк|осмотр)", text, re.I)
        recurring = INTERVAL_WORD.search(text) or CALENDAR_RATE.search(text) or re.search(r"\b(?:между|сверк|перерыв)", text, re.I)
        if explicit_interval or (not durations and recurring):
            names.append(periodic_parameter(text))
    if len(names) != 1:
        return None
    after = re.match(r"\s*(?:и|или)\s+(более|менее|больше|меньше)\b", text[match.end():], re.I)
    if inclusive:
        op = "le"
    elif after:
        op = "ge" if normalized(after[1]) in {"более", "больше"} else "le"
    else:
        op = next((code for code, pattern in BOUNDS.items() if re.search(pattern, prefix, re.I)), "eq")
    if op == "eq" and re.search(r"\bне\b", prefix, re.I):
        return None
    return dict(parameter=names[0], amount=amount, unit=unit, operator=op)


def extract_value(text: str, duration_patterns: tuple[tuple[str, str], ...]) -> dict[str, str] | None:
    term = TERM.fullmatch(text.strip().rstrip("."))
    if term:
        return dict(parameter="term:" + normalized(term[1]), amount=normalized(term[2]))
    text = re.sub(r",\s*кроме случаев прямой замены этого пункта дополнением[.]?\s*$", "", text, flags=re.I)
    text = re.sub(r",\s*если дополнение не заменяет этот пункт[.]?\s*$", "", text, flags=re.I)
    text = re.sub(r"^(?:с|по)\s+" + DATE_TOKEN + r"(?:\s+года)?\s+включительно\s+(?:взамен срока редакции \d+\s+)?", "", text, flags=re.I)
    if re.search(r"\b(?:если|кроме|за исключением|при условии|выбор зависит|либо|или)\b", text, re.I):
        return None
    for extractor in (elapsed, proportions, placement_or_action):
        if special := extractor(text):
            return special
    if re.search(r"\bдлит(?:ельност|ся)", text, re.I):
        cal = re.search(r"\bдлительность такта\b", text, re.I)
        amounts = list(QUANTITY.finditer(text))
        if len(amounts) == 1 and amounts[0].lastgroup in {"tick", "h", "min", "s", "ms"}:
            match = amounts[0]
            number = match["number"].lower()
            return numeric_requirement(text, match, NUMBER_WORDS.get(number, number), match.lastgroup, (),
                                       "unit:tick" if cal else "duration:elapsed")
        if cal:
            return dict(parameter="unit:tick")
    field = re.search(r'\bполе\s+«([^»]+)»\s+(?:должно в точности содержать|запишите)\s+строку\s+«([^»]+)»', text, re.I)
    if field:
        return dict(parameter="literal:" + normalized(field[1]), amount=field[2])
    choice = re.search(r"\bиспольз(?:уют\s+(?:исключительно|только)|уйте)\s+([а-яё]+(?:ую|юю))\s+([а-яё-]+\s+[а-яё-]+)", text, re.I)
    if choice and not re.search(r"\bне\s+$", text[:choice.start()], re.I):
        return dict(parameter="choice:" + normalized(choice[2]), amount=normalized(choice[1]))
    durations = tuple("duration:" + name for name, pattern in duration_patterns if re.search(pattern, text, re.I))
    if re.search(DATE_TOKEN, text, re.I):
        try:
            deadline = action_deadline(text)
        except (ValueError, OverflowError):
            return None
        if not deadline or durations:
            return None
        return dict(parameter="deadline", amount=deadline[0].isoformat(), unit="date", operator=deadline[1])
    quantities = list(QUANTITY.finditer(text))
    counts = list(ITEM_COUNT.finditer(text))
    rates = list(CALENDAR_RATE.finditer(text))
    adjectives = [m for m in MONTH_ADJECTIVE.finditer(text)
                  if PERIOD_BEFORE.search(text, 0, m.start()) or PERIOD_AFTER.match(text, m.end())]
    if quantities or rates or adjectives or counts:
        if len(quantities) + len(rates) + len(adjectives) + len(counts) != 1:
            return None
        match = (quantities or rates or adjectives or counts)[0]
        if quantities or counts:
            number = match["number"].casefold()
            amount = NUMBER_WORDS.get(number, number.replace(",", "."))
            unit = "count" if counts else match.lastgroup
        elif adjectives:
            if re.search(r"\w+-\s*и\s*$", text[:match.start()], re.I):
                return None
            stem = normalized(match["stem"])
            amount, unit = MONTH_STEMS.get(stem, stem), "calendar_month"
        else:
            amount, unit = {"quarter": ("3", "calendar_month"), "half": ("6", "calendar_month"),
                            "month": ("1", "calendar_month"), "year": ("1", "year")}[match.lastgroup]
        parameter = ":".join(filter(None, ("count", normalized(match["modifier"] or ""), match.lastgroup))) if counts else ""
        return numeric_requirement(text, match, amount, unit, durations, parameter)
    if not re.search(r"\b(?:не|нельзя|запрещ\w*)\b", text, re.I):
        field = CONTAINS_FIELD.fullmatch(text.strip()) or INCLUDE_FIELD.fullmatch(text.strip())
        if field:
            form = normalized(re.sub(r"\bкажд(?:ого|ой|ом|ую)\s+", "", field["form"], flags=re.I))
            key = "modality:состав " + form + " " + normalized(field["field"])
            return dict(parameter=key, amount="may" if field.groupdict().get("policy") == "может" else "must")
    text = re.sub(r"\bне\s+запрещ(?:ается|ено)\b", "разрешается", text, flags=re.I)
    for code, pattern in MODALS.items():
        modal = re.search(rf"\b(?:{pattern})\b", text, re.I)
        if modal:
            action = text[modal.end():]
            action = re.split(r"\s+(?:согласно|в соответствии с|на основании)\b|[.;]", action, maxsplit=1, flags=re.I)[0]
            if not action.strip(" ."):
                action = text[:modal.start()]
            action = normalized(action)
            if action and not any(re.search(rf"\b(?:{other})\b", action, re.I) for other in MODALS.values()):
                object_property = re.search(r"\bцвет\s+([а-яё-]+)", text, re.I)
                chosen_color = re.search(r"\b(?:зел[её]н|син|красн|ж[её]лт|бел|черн|чёрн|сер|голуб)\w*\s+([а-яё-]+)", text, re.I)
                if object_property or chosen_color:
                    noun = (object_property or chosen_color)[1].casefold()
                    if re.search(r"\b(?:выбрать|выбору|выбира\w*|произвольн\w*)\b", text, re.I):
                        action = "выбор цвета " + re.sub(r"(?:у|и|а|ой|е)$", "", noun)
                return dict(parameter="modality:" + action, amount=code)
            return None
    return None


def clause_role(text: str, refs: tuple[str, ...]) -> str:
    if re.search(r"\b(?:данная|настоящая) инструкция\b|\bпо (?:данной|настоящей) инструкции\b", text, re.I):
        return "instruction"
    if re.search(r"\b(?:регламент|стандарт|норматив)\s+(?:устанавливает|предписывает|требует)\b", text, re.I):
        return "general"
    if refs and re.search(r"\b(?:согласно|в соответствии с|руководствоваться|применять|основание)\b", text, re.I):
        return "instruction"
    if re.match(r"(?:проверьте|осмотрите|измерьте|выполните|замените|проверять|проводить|осматривать|измерять)\b", text, re.I):
        return "instruction"
    return ""


SECTION_LINK = re.compile(r"\b(?:п\.\s*|пункт(?:е|а|у|ом)?\s+)(\d+(?:\.\d+)*)(?!\w)", re.I)
MODEL = re.compile(r"\bмодел(?:ь|и)\s*[:№]?\s*(?:«([^»]+)»|([\w-]+))", re.I)


def measured_items(text: str, parameter: str) -> tuple[str, ...]:
    if parameter == "deadline":
        label = re.search(r"\b(бел|зелен|красн|син|желт|черн|сер|голуб)(?:ые|ие|ая|яя|ый|ий|ой|ую|юю|ое|ее)\s+([а-я]+?)"
                          r"(?:ы|и|а|у)?\b", normalized(text))
        return (label[1] + " " + label[2],) if label else ()
    if parameter in {"задержка", "выдержка", "объём"} or parameter not in PARAMETERS:
        return ()
    measure = "(?:" + PARAMETERS[parameter] + r")\w*"
    subject = re.search(r"\b" + measure + r"\s+([а-яё-]+)", text, re.I)
    if subject and re.fullmatch(r"с|в|не|до|от|более|менее|больше|меньше|выше|ниже|строго|"
                                r"равн\w*|состав\w*|долж\w*|максим\w*|миним\w*", subject[1], re.I):
        subject = None
    oblique = re.search(r"\b([а-яё-]+)\s+(?:длиной|массой|толщиной|диаметром|шириной|высотой|весом)\b", text, re.I)
    name = oblique[1] if oblique else subject[1] if subject else ""
    if not name:
        return ()
    def stem(value: str) -> str:
        return re.sub(r"(?:ами|ями|ом|ем|ой|ою|а|я|у|ы|и|е)$", "", normalized(value))
    names = {stem(name)}
    synonyms = re.search(r"[«\"]([^»\"]+)[»\"]\s+и\s+[«\"]([^»\"]+)[»\"]\s+(?:обозначают|означают)\s+(?:одну и ту же|один и тот же|одно и то же)\b", text, re.I)
    if synonyms:
        aliases = {stem(s) for s in synonyms.groups()}
        inflected = {alias[:-1] for alias in aliases if alias.endswith("ь")}
        if names & (aliases | inflected):
            names.update(aliases)
    return tuple(sorted(names))


def table_fields(section: DocumentSection) -> tuple[str, str, str, str]:
    text, scope, variant, basis = [], "", "", ""
    unit_label = r"единиц|^ед\.\s*изм"
    unit_pattern = r"(?<!\w)(?:" + "|".join(UNITS.values()) + r")(?!\w)"
    unit_column = next((value for label, value in section.columns if re.search(unit_label, label, re.I)), "")
    for label, value in section.columns:
        if re.search(r"объект|изделие|узел|агрегат|модель", label, re.I):
            scope = object_name(value)
        elif re.search(r"исполнение|модификация|вариант", label, re.I):
            variant = variant_name(value)
        elif re.search(r"основание|ссылк|источник|документ", label, re.I):
            basis = value
        elif not re.search(r"пункт|^№|^номер|" + unit_label, label, re.I):
            if re.fullmatch(r"\d+(?:[.,]\d+)?", value):
                unit_match = re.search(unit_pattern, label, re.I)
                unit = unit_match[0] if unit_match else unit_column
                value = f"{value} {unit}".strip()
            text.extend((label, value))
    return " ".join(text), scope, variant, basis


def extract_natural(section: DocumentSection, duration_patterns: tuple[tuple[str, str], ...]) -> Claim:
    text = section.text.strip()
    if section.role == "edition":
        return Claim("edition", quote=section.version_quote or text, parameter="revision", amount=section.entry.version,
                     priority=section.priority)
    if section.role in {"instruction", "general"} and not section.basis and not section.columns:
        measure = labelled_measure(section, LABELLED_QUANTITY, normalized)
        if measure is not None:
            return measure
        if (section.clause_heading and normalized(section.clause_heading) == "общие положения"
                and not re.search(r"\d|\b(?:долж|обязател|требуется|запрещ|необходим|следует)\w*", text, re.I)):
            return Claim("context", quote=text)
    table_text, table_object, table_variant, table_basis = table_fields(section)
    refs, ref_version = explicit_references(text)
    basis = table_basis or section.basis
    if not refs and basis:
        refs, ref_version = explicit_references(basis)
        if not refs and re.fullmatch(rf"(?:{CODE}|[A-ZА-ЯЁ]{{1,8}})", basis):
            refs = (basis,)
    link = (SECTION_LINK.search(text) or SECTION_LINK.search(basis)) if len(refs) == 1 else None
    role = section.role or clause_role(text, refs)
    obj, variant = identify_scope(text, section)
    obj, variant = table_object or obj, table_variant or variant
    exclusion = re.search(r"(?:(?:на\s+)?исполнени[ея]\s+([\w-]+)\s+исключение\s+не\s+распространяется|исключение\s+не\s+распространяется\s+на\s+исполнени[ея]\s+([\w-]+))", text, re.I)
    excluded = tuple(normalized(x) for x in exclusion.groups() if x) if exclusion else ()
    substantive = text[:exclusion.start()].rstrip(" .") if exclusion else text
    fields = extract_value(table_text or substantive, duration_patterns)
    condition = section.condition or circumstance(re.sub(r"^объект\s+[^.;]+[.;]\s*", "", substantive, flags=re.I))
    if not fields and role in {"general", "exception", "instruction"}:
        front = re.search(r"\bесли\s+([^,.;!?]+),\s*(.+)", substantive, re.I)
        back = re.search(r"^(.+),\s*если\s+([^,.;!?]+)[.!]?\s*$", substantive, re.I)
        if front or back:
            clause, qualifier = (front[2], front[1]) if front else (back[1], back[2])
            fields = extract_value(clause, duration_patterns)
            if fields:
                condition = "; ".join(sorted({value.strip() for value in (condition, qualifier) if value.strip()},
                                             key=str.casefold))
    directive = re.sub(r"^(?:объект|исполнение|модель)\s+[^.!?]+\.\s*", "", text, flags=re.I)
    citation_only = re.match(
        r"^(?:см\.|смотри(?:те)?\b|применять\b|использовать\b|руководствоваться\b|ссылка\s+на\b|основание\s*:)",
        directive, re.I)
    if (not fields and len(refs) == 1 and (ref_version or link) and citation_only
            and not QUANTITY.search(text) and "?" not in text):
        fields = dict(parameter="revision", amount=ref_version or link[1])
    if (role == "general" and not fields and link and refs and re.search(
            r"\b(?:срок|интервал|периодичность)\s+\w+.*?установлен\w*\s+(?:только\s+)?в пункте", text, re.I)):
        fields = dict(parameter=periodic_parameter(text))
    if role == "exception" and variant and re.search(r"\bисключение отменено\b", text, re.I):
        role, fields = "denial", dict(parameter="interval")
    if role == "exception" and excluded and not fields:
        role, fields = "denial", dict(parameter="interval")
        variant = excluded[0]
    if role == "exception" and not variant and fields:
        role = "general"
    if fields and fields["parameter"].startswith("term:") and not obj:
        obj = fields["parameter"]
    if fields and fields["parameter"] == "revision" and not obj and refs:
        obj = refs[0]
    if fields and not obj and role == "general":
        role = "unknown"
    if not fields or not role or (role == "exception" and not variant):
        unknown_parameter = "unknown"
        if role in {"general", "exception", "instruction"}:
            named = [name for name, pattern in PARAMETERS.items() if re.search(r"\b" + pattern, substantive, re.I)]
            normative = re.search(r"\b(?:долж|треб|необходим|устан|предел|норм|допуст|равн|состав|интервал|не\s+(?:более|менее))\w*", substantive, re.I)
            if role != "instruction" and not normative and not QUANTITY.search(substantive) and not re.search(r"[:=<>≤≥?]", substantive):
                named = []

            named.extend("duration:" + name for name, pattern in duration_patterns if re.search(pattern, substantive, re.I))
            if role != "instruction" and not named and re.search(r"\b(?:интервал|периодичност|между проверками|частот\w* провер|проверк|проверя)\w*", substantive, re.I):
                named.append("interval")
            if len(named) == 1:
                unknown_parameter = named[0]
        if role != "instruction":
            role = "unknown"
        fields = {"parameter": unknown_parameter}
    model = MODEL.search(text)
    model_name = normalized(model[1] or model[2]) if model else ""
    linked_exceptions = re.search(r"\bисключени\w*\s*:\s*(.+)", text, re.I)
    exception_refs = explicit_references(linked_exceptions[1])[0] if linked_exceptions else ()
    return Claim(role, obj, variant, references=refs, quote=text, reference_version=ref_version, condition=condition,
                 context_sections=section.context_sections,
                 exception_references=exception_refs,
                 overrides_reference=role in {"general", "exception"} and len(refs) == 1 and bool(re.search(
                     r"\b(?:взамен|замен[её]н(?:а|о)?|этот пункт прямо заменяет пункт)\b", text, re.I)),
                 priority=section.priority, reference_section=link[1] if link else "", excluded_variants=excluded,
                 ambiguous_variant=section.ambiguous_variant,
                 model=model_name, items=measured_items(table_text or text, fields["parameter"]), **fields)
