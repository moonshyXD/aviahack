"""Ground proposed spans against one immutable clause before building a scalar Claim."""
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import os
import re
from time import monotonic

from .action_deadlines import NUMBERS, parse_action_deadline
from .adapters import GrammarExtractor
from .deepseek import DEFAULT_MODEL, ITMAI_COMPLETIONS, DeepSeek, ProviderError, endpoint
from .disclosure import technical_text
from .document_input import DocumentSection
from .natural import NUMBER_WORDS

_WORD_NUMBERS = {**NUMBER_WORDS, **NUMBERS}
_NUMBER = r"(?:\d{1,6}|" + "|".join(_WORD_NUMBERS) + ")"
_MAX = r"within|no later than|no more than|at most|(?:an |the )?upper limit of|не более|не более чем|не позднее чем через|в течение|верхний предел"
_MIN = r"at least|no less than|не менее|нижний предел"
_LIMIT = re.compile(r"(?:(?P<max>"+_MAX+r")|(?P<min>"+_MIN+r"))\s+(?P<n>"+_NUMBER+r")\s+"
                    r"(?P<u>(?:calendar )?days?|(?:calendar )?months?|месяц(?:а|ев)?|день|дня|дней|сутки|суток)", re.I)
_ANCHOR = re.compile(r"(?:after|following|from|после|со дня|от даты|с момента)\s+[\w-]+(?: [\w-]+){0,12}", re.I)
_AD_ANCHORS = {"after the effective date of this ad", "after this directive becomes effective",
               "после вступления директивы в силу", "со дня вступления директивы в силу"}
_RISK = re.compile(r"\b(?:unless|except|if|when|without|only|whichever|notwithstanding|may|previously|already|waived|"
                   r"not|never|or|and|instead|prohibited|draft|revoked|superseded|recommended|was|were|"
                   r"до|если|кроме|только|без|ранее|уже|либо|или|и|не|запрещ\w*|отмен\w*|проект\w*|рекоменд\w*|групп\w*)\b", re.I)
_CLOCK = re.compile(r"\b" + _NUMBER + r"\s+(?:calendar\s+)?(?:days?|months?|hours?|cycles?|день|дня|дней|сут\w*|месяц\w*|час\w*|цикл\w*)\b", re.I)
# Validate the grammatical relationship around the verbatim slots. In particular,
# "LIMIT is subject to ACTION" expresses a condition, not a deadline for ACTION.
_LINK = (r"(?:has|shall be completed|must be completed|is completed|укладывается в|"
         r"должна быть выполнена|должно быть выполнено|отводится|предоставляется)")
_DEADLINE_FRAME = re.compile(
    r"(?:<action> " + _LINK + r" <limit> <anchor>|"
    r"<anchor>,? <action> " + _LINK + r" <limit>)\.?"
)
_FIELDS = {"status", "action", "object", "limit", "anchor", "conditions"}


def normalized(text):
    return " ".join(text.casefold().replace("ё", "е").split())


def single_span(text, value):
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 400:
        return None
    matches = list(re.finditer(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text))
    return matches[0].span() if len(matches) == 1 else None


def verified(section, base, data):
    if not isinstance(data, dict) or set(data) != _FIELDS or data["status"] != "single" or data["conditions"] != []:
        return None
    text = section.text.strip()
    if re.search(r'[.;!?«»“”"]', text.removesuffix(".")) or len(_CLOCK.findall(normalized(text))) != 1:
        return None
    spans = {key: single_span(text, data[key]) for key in ("action", "object", "limit", "anchor")}
    if not all(spans.values()):
        return None
    a, b = spans["action"]
    x, y = spans["object"]
    if not (a <= x < y <= b) or spans["action"] == spans["object"]:
        return None
    limit = _LIMIT.fullmatch(normalized(data["limit"]))
    anchor = normalized(data["anchor"])
    action = normalized(data["action"])
    obj = normalized(data["object"])
    if not limit or not _ANCHOR.fullmatch(anchor) or _RISK.search(action + " " + anchor):
        return None
    if not re.fullmatch(r"[\w -]+", action) or not re.fullmatch(r"[\w -]+", obj) or len(action.split()) > 16:
        return None
    frame = text
    last_start = len(text)
    for (start, end), key in sorted(((spans[k], k) for k in ("action", "limit", "anchor")), reverse=True):
        if end > last_start:
            return None
        frame = frame[:start] + "<" + key + ">" + frame[end:]
        last_start = start
    if not _DEADLINE_FRAME.fullmatch(normalized(frame)):
        return None
    unit = "calendar_month" if limit["u"].endswith(("month", "months")) or limit["u"].startswith("месяц") else "day"
    amount = _WORD_NUMBERS.get(limit["n"], limit["n"])
    op = "le" if limit["max"] else "ge"
    role = "general" if section.role == "easa_text" else section.role
    parameter = "duration:clause:" + action + " | " + anchor
    if anchor in _AD_ANCHORS and op == "le":
        key = parse_action_deadline(f"Within {amount} {'months' if unit == 'calendar_month' else 'days'} "
                                    f"after the effective date of this AD, {action}.")
        if key:
            parameter = key.parameter
    if section.object_id and section.role != "easa_text" and normalized(section.object_id) != obj:
        return None
    # EASA paragraphs can inherit conditions elsewhere on the page or in
    # another clause. A local reading cannot establish those conditions.
    condition = "подтверждены область применения и исключения директивы" if section.role == "easa_text" else base.condition
    return replace(base, kind=role, object_id=base.object_id or section.object_id or obj, parameter=parameter,
                   months=None, amount=amount, operator=op, unit=unit, quote=text,
                   condition=condition, priority=section.priority,
                   extraction_spans=tuple((key, data[key]) for key in ("action", "object", "limit", "anchor")))


class ModelExtractor:
    max_calls = 12
    budget_seconds = 32

    def __init__(self, provider, version, request_timeout=10, budget_seconds=None):
        self.provider = provider
        self.version = version
        self.rules = GrammarExtractor()
        self.events = []
        self.request_timeout = request_timeout
        self.remaining = self.budget_seconds if budget_seconds is None else budget_seconds
        self.calls = 0
        self.failed = None

    def extract(self, section, knowledge):
        base = self.rules.extract(section, knowledge)
        if not isinstance(section, DocumentSection) or section.role not in {"general", "instruction", "easa_text"}:
            return base
        if base.kind not in {"unknown", "instruction", "general"} or (base.parameter != "unknown" and (base.amount or base.months is not None)):
            return base
        if (section.columns or section.variant or section.uncertain_header or section.condition or section.ambiguous_variant
                or base.model or base.variant or base.condition or base.reference_version or base.context_sections):
            return base
        if section.role == "easa_text" and not re.fullmatch(r"\d+(?:\.\d+)*", section.entry.address.section_id):
            return base
        text = section.text.strip()
        if not re.search(r"\b(?:сут\w*|день|дня|дней|месяц\w*|days?|months?)\b", text, re.I):
            return base
        event = {"document": section.entry.address.doc_id, "section": section.entry.address.section_id, "version": section.entry.version,
                 "fragment": section.entry.address.fragment}
        if len(text) > 4800:
            event["status"] = "too_long"
        elif technical_text(text) is None:
            event["status"] = "privacy_withheld"
        elif self.failed:
            event["status"] = "provider_unavailable"
        elif self.calls >= self.max_calls or self.remaining < 1:
            event["status"] = "budget_exhausted"
        else:
            self.calls += 1
            start = monotonic()
            try:
                data = self.provider.read(text, section.role, min(self.request_timeout, self.remaining))
                notes = {}
                if section.role == "easa_text" and isinstance(data, dict) and "review" in data:
                    data = dict(data)
                    notes = data.pop("review")
                unresolved = not isinstance(notes, dict) or notes.get("group") or notes.get("reference")
                claim = None if unresolved else verified(section, base, data)
                if claim:
                    event["status"] = "accepted"
                    base = claim
                else:
                    event["status"] = "unverified"
                    conditions = data.get("conditions") if isinstance(data, dict) else None
                    quotes = [c for c in conditions if single_span(text, c)] if isinstance(conditions, list) else []
                    if quotes:
                        event.update(status="needs_context", conditions=quotes)
                    if isinstance(notes, dict):
                        for field in ("modality", "group", "deadline", "reference"):
                            value = notes.get(field)
                            if single_span(text, value):
                                quotes.append(value)
                    if quotes:
                        base = replace(base, review_quotes=tuple(dict.fromkeys(quotes)))
            except ProviderError as error:
                event["status"] = str(error)
                if str(error) != "invalid_response":
                    self.failed = str(error)
            finally:
                self.remaining -= monotonic() - start
        self.events.append(event)
        if event["status"] not in {"accepted", "unverified", "needs_context", "too_long", "privacy_withheld"}:
            return replace(base, retry_extraction=True)
        return base

    def annotate(self, report, run):
        counts = dict(Counter(e["status"] for e in self.events))
        origins = [{"document": addr.doc_id, "section": addr.section_id, "fragment": addr.fragment,
                    "fields": dict(claim.extraction_spans)} for addr, claim in sorted(run.claims.items())
                   if claim.extraction_spans]
        report["llm_extraction"] = {"provider": "deepseek", "model": self.provider.model,
                                    "calls": self.calls, "counts": counts, "clauses": list(self.events), "verified": origins}
        if counts.get("privacy_withheld"):
            report["warnings"].append(f"Обработаны только локально: {counts['privacy_withheld']} пунктов. Текст этих пунктов не разрешён для отправки в DeepSeek.")
        if any(status not in {"accepted", "privacy_withheld"} for status in counts):
            report["warnings"].append("Дополнительный разбор DeepSeek не подтвердил часть требований: " +
                                      ", ".join(f"{key}={value}" for key, value in counts.items() if key != "accepted") + ".")


def deepseek_enabled():
    return bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())


def extractor_version(mode=None):
    if mode == "template" or not deepseek_enabled():
        return GrammarExtractor.version
    model = os.environ.get("DEEPSEEK_MODEL", "").strip() or DEFAULT_MODEL
    tag = sha256(endpoint().encode()).hexdigest()[:12]
    return f"{GrammarExtractor.version}+deepseek-v3/{model}/{tag}"


def configured_extractor(mode=None):
    if mode not in (None, "template", "deepseek"):
        raise ValueError("Неизвестный режим сверки.")
    if mode == "template":
        return GrammarExtractor()
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        if mode == "deepseek":
            raise ValueError("На стенде не настроен ключ DeepSeek.")
        return GrammarExtractor()
    provider = DeepSeek(key, os.environ.get("DEEPSEEK_MODEL", "").strip() or DEFAULT_MODEL, endpoint())
    if provider.url == ITMAI_COMPLETIONS:
        return ModelExtractor(provider, extractor_version(), request_timeout=30, budget_seconds=60)
    return ModelExtractor(provider, extractor_version())


def annotate_extraction(extractor, report, run):
    report["analysis_mode"] = "deepseek" if isinstance(extractor, ModelExtractor) else "template"
    if isinstance(extractor, ModelExtractor):
        extractor.annotate(report, run)
    else:
        report["llm_extraction"] = {"provider": None, "calls": 0, "counts": {}, "clauses": []}
