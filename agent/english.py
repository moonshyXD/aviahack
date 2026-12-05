"""Deterministic adapters for English inspection intervals and cited AMP revision deadlines."""
import re

from . import easa
from .action_deadlines import parse_action_deadline
from .domain import Claim
from .natural import object_name


AMP_REFERENCE = re.compile(r"(EASA AD\s+" + easa.AD_NUMBER + r")\s*,?\s*(?:п\.|пункт|paragraph|para\.)\s*(\d+(?:\.\d+)*)", re.I)
EN_NUMBERS = {name: str(n) for n, name in enumerate(
    ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"))}
NUMBER = r"(?:\d{1,4}|" + "|".join(EN_NUMBERS) + ")"
EN_PROGRAM = r"(?:AMP|aircraft maintenance program(?:me)?)"
AMP_DEADLINE = re.compile(
    r"(?:(?:(?:revise|update) the approved " + EN_PROGRAM + r"|the approved " + EN_PROGRAM +
    r" (?:must|shall) be (?:revised|updated)) (?:within|no later than) (" + NUMBER +
    r") months? after (?:the effective date of this AD|this AD (?:becomes|became) effective)|"
    r"пересмотр(?:ите|еть) утвержд[её]нную AMP (?:в течение|не позднее чем через) "
    r"(\d{1,4}) месяц(?:а|ев)? после вступления директивы в силу)\.", re.I)
AMP_SCOPE = {
    "the model and configuration are applicable. the amp was not previously revised.",
    "this model and configuration are covered. the amp has not previously been revised.",
    "модель и конфигурация применимы. ранее amp не пересматривалась.",
}
OBJECT = r"[\w-]+(?: [\w-]+){0,3}?"
UNITS = r"(?P<amount>" + NUMBER + r") (?P<unit>(?:calendar )?months?|years?)"
PERIOD = re.compile(
    r"(?:(?:inspect|check) (?:the )?(?P<object>" + OBJECT + r")|(?:the )?(?P<passive>" + OBJECT + r") "
    r"(?:shall|must) be (?:inspected|checked)) (?:at intervals? (?:not exceeding|not to exceed|of no more than)|"
    r"(?P<exact>(?:once )?every)) " + UNITS + r"\.?", re.I)
INSPECTION_LIMIT = re.compile(r"(?:the )?interval between inspections of (?:the )?(?P<object>" + OBJECT +
                              r") (?:must|shall) not exceed " + UNITS + r"\.?", re.I)
OBJECT_ALIASES = {"logbook": "журнал", "pump": "насос", "filter": "фильтр", "valve": "клапан"}


def scope_id(label):
    label = object_name(label)
    return OBJECT_ALIASES.get(label, label)


def extract_english(section):
    if section.role == "easa_alternative":
        return Claim("context", section.object_id, quote=section.text.partition("Ref. Publications:")[0].strip(),
                     parameter="alternative_method")
    if section.role in {"easa_action_limit", "easa_uncertain_action_limit"}:
        deadline = parse_action_deadline(easa.directive_words(section.text))
        if deadline:
            return Claim("general", section.object_id, parameter=deadline.parameter, amount=deadline.amount,
                         unit=deadline.unit, operator="le", quote=section.text.strip(),
                         condition="уточнено действие остальных условий директивы" if
                         section.role == "easa_uncertain_action_limit" else "", context_sections=section.context_sections)
        return Claim("unknown", section.object_id, quote=section.text.strip(), parameter="unknown")
    if section.role == "easa_context":
        return Claim("context", section.object_id, quote=section.text.strip(), parameter="applicability")
    if section.role in {"easa_text", "easa_partial", "easa_limit", "easa_unresolved_limit"}:
        if section.role in {"easa_limit", "easa_unresolved_limit"}:
            limit = easa.LIMIT.match(easa.directive_words(section.text))
            if limit:
                return Claim("general", section.object_id, quote=re.sub(r"\s+Credit:$", "", section.text.strip()), parameter=easa.PARAMETER,
                             amount=limit[1], operator="le", unit="calendar_month",
                             condition=(easa.CONDITION if section.role == "easa_limit" else
                                        "уточнено действие дополнительного ограничения в директиве"),
                             context_sections=section.context_sections)
        return Claim("unknown", section.object_id, quote=section.text.strip(), parameter="unknown")
    if section.role not in {"general", "instruction"}:
        return None
    text = easa.compact(section.text)
    basis = easa.compact(section.basis)
    ad = AMP_REFERENCE.fullmatch(basis)
    if section.role == "instruction" and re.search(r"\bEASA AD\b", basis, re.I) and not ad:
        return Claim("instruction", quote=section.text.strip(), parameter=easa.PARAMETER)
    if ad and section.role == "instruction":
        doc = ad[1].upper()
        action = parse_action_deadline(text)
        if action and not (section.variant or section.uncertain_header or section.object_id or section.condition):
            return Claim("instruction", doc, parameter=action.parameter, amount=action.amount, unit=action.unit,
                         operator="le", quote=section.text.strip(), references=(doc,), reference_section=ad[2])
        deadline = AMP_DEADLINE.match(text)
        claim = dict(quote=section.text.strip(), parameter=easa.PARAMETER, references=(doc,), reference_section=ad[2])
        if deadline:
            scope = text[deadline.end():].strip().casefold()
            amount = (deadline[1] or deadline[2]).casefold()
            return Claim("instruction", doc, amount=EN_NUMBERS.get(amount, amount), operator="le", unit="calendar_month",
                         condition=easa.CONDITION if (scope in AMP_SCOPE and not section.variant and not section.uncertain_header
                                   and section.object_id.casefold() in {"", "amp", "approved amp", "утверждённая amp"}) else "",
                         **claim)
        return Claim("instruction", doc, **claim)
    match = PERIOD.fullmatch(text) or INSPECTION_LIMIT.fullmatch(text)
    if not match:
        if (section.role == "general" and section.object_id and
                re.search(r"\b(?:inspect(?:ed|ions?)?|check(?:ed|s)?)\b", text, re.I)):
            return Claim("unknown", scope_id(section.object_id), quote=section.text.strip(), parameter="interval")
        return None
    raw_obj = match["object"] or match["passive"]
    obj = scope_id(raw_obj)
    header = scope_id(section.object_id) if section.object_id else ""
    ref = re.fullmatch(r"(?:regulation|standard|регламент|стандарт)\s+([\w-]+)", basis, re.I)
    refs = (ref[1],) if ref else ()
    if (header and header != obj) or (basis and not ref):
        return Claim("unknown" if section.role == "general" else "instruction", obj, quote=section.text.strip(),
                     references=refs, parameter="unknown")
    return Claim(section.role, obj, variant=section.variant.casefold(), quote=section.text.strip(),
                 references=refs, parameter="interval", operator="eq" if match.groupdict().get("exact") else "le",
                 unit="year" if match["unit"].lower().startswith("year") else "calendar_month", amount=EN_NUMBERS.get(match["amount"].lower(), match["amount"]))
