"""Read the scope and inspection schedule stated in Russian aircraft documents."""
import re

from .calendar_dates import DATE_TOKEN, parse_date
from .domain import Claim
from .maintenance import AircraftScope, MAINTENANCE_FORM
from .rosaviatsiya_pdf import DIRECTIVE_NUMBER

PROGRAMME = re.compile(r"^(?:выписка из (?:учебной )?программы|(?:учебная )?программа) технического обслуживания\s*$", re.I | re.M)
_REFERENCE = re.compile(r"директива (?:летной годности )?росавиации №\s*(" + DIRECTIVE_NUMBER +
                        r")(?: от (" + DATE_TOKEN + r")(?: года)?)?,?\s*(?:пункт|п\.)\s*(\d+(?:\.\d+)*)\.?", re.I)
_WING_SECTIONS = re.compile(
    r"серег рельсов и подшипников навески секций (\d+(?:, \d+)*(?: и \d+)?) "
    r"предкрылка (левой и правой|левой|правой) (?:отъемных частей крыла|очк)")
_BULLETIN = "замена серег навески предкрылка"
_WEEKLY = "еженедельная форма ТО WY-Check/8 DY"
_FORM = r"wy[-‑–]check\s*/\s*8\s*dy"
_MODEL = r"[a-zа-я]{2,6}[-‑–][a-zа-я\d-]{1,14}"


def normalized(text):
    return " ".join(text.lower().replace("ё", "е").split())


def field(header, name):
    values = re.findall(r"^\s*" + name + r":[ \t]*([^\r\n]*)", header, re.I | re.M)
    return normalized(values[0]).rstrip(".") if len(values) == 1 else ""


def iso_date(text):
    match = re.fullmatch(r"(" + DATE_TOKEN + r")(?: года| г\.?)?", text, re.I)
    if not match:
        return ""
    try:
        return parse_date(match[1]).isoformat()
    except ValueError:
        return ""


def unknown_programme_context(header):
    for line in header.splitlines():
        if not line.strip() or PROGRAMME.fullmatch(line.strip()):
            continue
        if re.match(r"^(тип воздушного судна|заводской номер|дата программы|основание для сверки|состояние на дату программы):", line.strip(), re.I):
            continue
        if re.fullmatch(r"учебный пример(?: для проверки [\w-]+)?\. для реального технического обслуживания не применять\.", normalized(line)):
            continue
        return True
    return False


def programme_scope(header, directive_date):
    model = field(header, "тип воздушного судна")
    serial = field(header, "заводской номер")
    when = iso_date(field(header, "дата программы"))
    state = field(header, "состояние на дату программы")
    status = re.fullmatch(r"сервисный бюллетень по замене серег навески предкрылка (?:еще )?(не внедрен|внедрен)", state)
    return AircraftScope(model if re.fullmatch(_MODEL, model) else "",
                         ((int(serial), int(serial)),) if re.fullmatch(r"\d{1,9}", serial) else (),
                         when, _BULLETIN if status else "",
                         status[1] if status else "", directive_date, unknown_programme_context(header))


def inspection_object(description):
    description = re.sub(r" \(см\. рис\. [0-9., ()позрис]+\)", "", description)
    match = _WING_SECTIONS.fullmatch(description)
    if not match:
        return ""
    return f"осмотр серёг рельсов и подшипников навески секций {match[1]} предкрылка {match[2]} ОЧК"


def programme_claim(section):
    header = section.heading
    basis = _REFERENCE.fullmatch(field(header, "основание для сверки"))
    clause = normalized(section.text)
    operation = re.fullmatch(r"осмотр (.+?) проводить (.+?)\.?", clause)
    obj = inspection_object(operation[1]) if operation else ""
    schedule = operation[2] if obj else ""
    days = re.fullmatch(r"один раз в ([1-9]\d{0,3}) календарн(?:ый день|ых (?:дня|дней))", schedule)
    amount = ""
    if re.fullmatch(r"на каждой еженедельной форме то " + _FORM, schedule):
        amount = _WEEKLY
    elif days:
        amount = days[1]
    return Claim("instruction", obj, parameter=MAINTENANCE_FORM,
                 amount=amount, unit="day" if days else "form", quote=section.text,
                 references=("ДЛГ " + basis[1],) if basis else (), reference_section=basis[3] if basis else "",
                 aircraft_scope=programme_scope(header, (iso_date(basis[2]) or "не установлена") if basis and basis[2] else ""), context_sections=("heading",))


def directive_claim(section):
    clause = normalized(section.text)
    # OCR layout and illustrations may interrupt the operation. Only accept the stated sequence.
    rule = re.fullmatch(
        r"\d+\. начиная с (\d{2}\.\d{2}\.\d{4}), на еженедельных формах то " + _FORM +
        r" на вс (" + _MODEL + r") зав\. № ([\d, ]+(?: и с № \d+ по № \d+)?) выполнять осмотры "
        r"(.+?) в соответствии с положениями п\. [\dа-я. ()]+ работ рэ № [\d, и-]+ до "
        r"внедрения сервисного бюллетеня № [\w -]+ «крыло\s*-\s*замена серег навески предкрылка»"
        r"(?: \(планируемый срок выпуска сб\s*-\s*\d{2}\.\d{2}\.\d{4}\))?\.", clause)
    if not rule or not (start := iso_date(rule[1])) or not (obj := inspection_object(rule[4])):
        return Claim("unknown", quote=section.text)
    numbered, _, interval = rule[3].partition(" и с № ")
    if not re.fullmatch(r"\d{1,9}(?:, \d{1,9})*", numbered):
        return Claim("unknown", quote=section.text)
    ranges = [(int(n), int(n)) for n in numbered.split(", ")]
    if interval:
        low, high = map(int, interval.split(" по № "))
        if low > high:
            return Claim("unknown", quote=section.text)
        ranges.append((low, high))
    header = re.fullmatch(r"применимость\s*[-–—:]\s*самолеты (" + _MODEL + r")\.?", normalized(section.heading))
    uncertain_scope = section.uncertain_header or not header or header[1] != rule[2]
    return Claim("general", obj, parameter=MAINTENANCE_FORM, amount=_WEEKLY,
                 unit="form", quote=section.text, context_sections=section.context_sections,
                 aircraft_scope=AircraftScope(rule[2], tuple(ranges), start, _BULLETIN, "не внедрен",
                                              section.entry.version, bool(uncertain_scope)))


def extract_rosaviatsiya(section):
    if section.role == "ra_programme":
        return programme_claim(section)
    if section.role == "ra_clause":
        return directive_claim(section)
    if section.role == "ra_context":
        return Claim("unknown" if section.entry.read_issue else "context", quote=section.text)
    return None
