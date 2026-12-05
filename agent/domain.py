"""Immutable claims, source evidence and deterministic requirement comparisons."""

from dataclasses import dataclass, replace
from typing import Literal
from .constraints import Limit, consistent, equivalent_unspecified_limits
from .maintenance import AircraftScope, MAINTENANCE_FORM
from .review import ExpertReview, ReviewPolicy

Kind = Literal["instruction", "general", "exception", "denial", "unknown", "edition", "context"]
AD_ACTION_DEADLINE = "duration:ad_effective:"


@dataclass(frozen=True, order=True)
class Address:
    doc_id: str
    section_id: str
    fragment: str = ""


@dataclass(frozen=True)
class Claim:
    kind: Kind
    object_id: str = ""
    variant: str = ""
    months: int | None = None
    references: tuple[str, ...] = ()
    quote: str = ""
    parameter: str = "interval"
    amount: str = ""
    unit: str = ""
    operator: str = "eq"
    reference_version: str = ""
    priority: int = 0
    reference_section: str = ""
    excluded_variants: tuple[str, ...] = ()
    model: str = ""
    items: tuple[str, ...] = ()
    exception_references: tuple[str, ...] = ()
    condition: str = ""
    ambiguous_variant: str = ""
    overrides_reference: bool = False
    context_sections: tuple[str, ...] = ()
    extraction_spans: tuple[tuple[str, str], ...] = ()
    retry_extraction: bool = False
    review_quotes: tuple[str, ...] = ()
    aircraft_scope: AircraftScope | None = None
    limit_wording: str = ""

    def covers(self, instruction: "Claim") -> bool:
        return bool(self.object_id) and self.object_id == instruction.object_id and (
            not self.variant or self.variant == instruction.variant or instruction.variant in self.excluded_variants
        ) and (not self.model or self.model == instruction.model) and (
            not self.items or not instruction.items or bool(set(self.items).intersection(instruction.items))
        ) and (self.kind == "denial" or self.parameter == instruction.parameter)

    def missing_scope(self, instruction: "Claim") -> str:
        missing = []
        if self.model and not instruction.model:
            missing.append("модель")
        if self.variant and not instruction.variant:
            missing.append("исполнение")
        if missing and self.covers(replace(instruction, model=instruction.model or self.model,
                                           variant=instruction.variant or self.variant)):
            return " и ".join(missing)
        return ""


@dataclass(frozen=True)
class Evidence:
    doc_id: str
    version: str
    section_id: str
    quote: str
    role: str
    source_file: str = ""
    fragment: str = ""
    scope_quote: str = ""

    @property
    def address(self) -> Address:
        return Address(self.doc_id, self.section_id, self.fragment)


@dataclass(frozen=True)
class SourceFact:
    claim: Claim
    evidence: Evidence


@dataclass(frozen=True)
class Finding:
    case_id: str
    verdict: str
    rule_id: str
    recommended_months: int | None
    evidence: tuple[Evidence, ...]
    reason: str
    type: str = "dates"
    severity: str = "review"
    confidence: str = "low"
    proposal: str | None = None
    expert_review: ExpertReview | None = None
    requirement_id: str = ""
    basis_indices: tuple[int, ...] = ()
    priority_documents: tuple[str, ...] = ()
    comparison_pairs: tuple[tuple[int, int], ...] = ()
    object_id: str = ""


def align_cases(previous: dict[str, str], current: dict[str, str]) -> dict[str, str]:
    """Public card addresses can change when a clause acquires a second requirement."""
    pairs = {key: key for key in previous.keys() & current.keys()}
    old_ids = {logical: key for key, logical in previous.items() if logical and key not in pairs}
    for key in current.keys() - pairs.keys():
        if current[key] in old_ids:
            pairs[key] = old_ids.pop(current[key])
    return pairs


def compare_interval(
    target: SourceFact,
    general: tuple[SourceFact, ...],
    exceptions: tuple[SourceFact, ...],
    gaps: tuple[str, ...],
    policy: ReviewPolicy,
    supporting: tuple[SourceFact, ...] = (),
    overridden: frozenset[Address] = frozenset(),
    calibration: tuple[SourceFact, ...] = (),
    context: tuple[Evidence, ...] = (),
) -> Finding:
    evidence = tuple(fact.evidence for fact in (target, *general, *exceptions, *supporting, *calibration)) + context
    case = target.evidence.section_id

    parameter = target.claim.parameter
    category = "dates" if parameter in {"interval", "deadline"} or parameter.startswith(("duration:", "interval:")) else "numeric"
    if parameter.startswith("modality:"):
        category = "modality"
    elif parameter.startswith(("term:", "literal:", "choice:")):
        category = "terminology"

    def unresolved(reason: str, cause: str = "insufficient_evidence", question: str = "") -> Finding:
        review = policy.assess(category, "needs_expert", cause, question)
        return Finding(case, "needs_expert", "missing_evidence", None, evidence, reason, category,
                       expert_review=review)

    if parameter == MAINTENANCE_FORM:
        if not target.claim.references:
            return unresolved("Не удалось установить директиву и пункт, указанные в программе.")
        if not target.claim.amount:
            return unresolved("Не удалось однозначно определить операцию или периодичность в программе.")
    if gaps and not general and target.evidence.source_file and parameter != "revision":
        fields = [name for name, present in (("объект", target.claim.object_id), ("параметр", parameter != "unknown"),
                                              ("значение", target.claim.months is not None or target.claim.amount)) if not present]
        if fields:
            return unresolved("Не удалось извлечь из инструкции: " + ", ".join(fields) + ".")
    if gaps:
        missing = ", ".join(sorted(set(gaps)))
        disputed = [fact.claim.ambiguous_variant for fact in general if fact.claim.ambiguous_variant and
                    (not target.claim.variant or target.claim.variant == fact.claim.ambiguous_variant)]
        if disputed:
            action = parameter.partition(":")[2] if parameter.startswith("interval:") else "проверки"
            return unresolved("Неясно, на какую операцию распространяется исключение.", "uncertain_scope",
                              f"Относится ли исключение для исполнения {disputed[0].upper()} к операции {action}?")
        variants = sorted({f.claim.variant.upper() for f in (*general, *exceptions) if f.claim.missing_scope(target.claim)
                           and f.claim.variant and not target.claim.variant})
        if variants:
            return unresolved("Не указано исполнение, от которого зависит применимое требование.", "uncertain_scope",
                              "Какое исполнение у объекта инструкции? В основании указаны " + ", ".join(variants) + ".")
        return unresolved("Уточните основание: " + missing, question=f"Как подтвердить основание ({missing}) для этого пункта?")
    if not general:
        return unresolved("Нужен применимый пункт документа с исходным требованием.")

    positive = tuple(f for f in exceptions if f.claim.kind == "exception"
                     and target.claim.variant not in f.claim.excluded_variants)
    denied_docs = {f.evidence.doc_id for f in exceptions if f.claim.kind == "denial"
                   or target.claim.variant in f.claim.excluded_variants}
    if any(f.evidence.doc_id in denied_docs for f in positive):
        return unresolved("Требуется уточнить противоречивые условия одного приложения.", "uncertain_scope",
                          "При каких условиях действует исключение из приведённого приложения?")

    applicable_general = tuple(f for f in general if f.evidence.address not in overridden)
    decisive = positive or applicable_general
    ranked = False
    if not positive and decisive and all(f.claim.priority > 0 for f in decisive):
        rank = max(f.claim.priority for f in decisive)
        decisive = tuple(f for f in decisive if f.claim.priority == rank)
        ranked = len(decisive) < len(applicable_general)
    priority_documents = tuple(sorted({f.evidence.doc_id for f in decisive})) if ranked else ()
    decisive = tuple(f for f in (*decisive, *supporting)
                     if f.evidence.address not in overridden)
    if not decisive:
        return unresolved("Не удалось установить действующее основание.")
    conditions = sorted({f.claim.condition for f in (*decisive, *calibration)
                         if f.claim.condition and f.claim.condition.casefold() != target.claim.condition.casefold()})
    if conditions:
        return unresolved("В основании есть условие, которое требуется подтвердить.", "uncertain_scope",
                          "Применимо ли к этой инструкции условие «" + "», «".join(conditions) + "»?")
    rule = "explicit_exception" if positive else "general_interval"
    if not positive and category != "dates":
        rule = "applicable_requirement"
    basis = "явное исключение" if positive else "применимое требование"
    uncertain_priority = False
    recommendation = None
    if parameter == MAINTENANCE_FORM:
        if len(decisive) != 1 or not decisive[0].claim.aircraft_scope or not target.claim.aircraft_scope:
            return unresolved("Не удалось установить единственное применимое требование к форме ТО.")
        requirement = decisive[0].claim
        issue = requirement.aircraft_scope.applicability_issue(target.claim.aircraft_scope)
        if issue:
            return unresolved(issue, "uncertain_scope", "Как подтвердить применимость требования к этой программе?")
        expected_label = requirement.amount
        target_label = target.claim.amount
        compatible = target.claim.unit == requirement.unit and expected_label == target_label
        if target.claim.unit == "day":
            # A fortnight can straddle two weekly forms. Short calendar periods need the actual schedule.
            if int(target_label) <= 14:
                return unresolved("Для сопоставления календарного интервала с формой ТО нужен график обслуживания.")
            days = int(target_label)
            if days % 10 == 1 and days % 100 != 11:
                unit = "календарный день"
            elif days % 10 in (2, 3, 4) and days % 100 not in (12, 13, 14):
                unit = "календарных дня"
            else:
                unit = "календарных дней"
            target_label = f"один раз в {days} {unit}"
    elif category in {"modality", "terminology"}:
        def value(claim: Claim) -> str:
            return claim.amount if parameter.startswith("literal:") else claim.amount.casefold().strip()
        values = {value(f.claim) for f in decisive}
        uncertain_priority = ranked and len({f.claim.amount.casefold().strip() for f in general}) > 1
        if "" in values or len(values) != 1 or not target.claim.amount:
            return unresolved("Не хватает однозначного определения или условия применимости.")
        expected = next(iter(values))
        actual = value(target.claim)
        compatible = expected == actual
        if parameter.startswith("term:") and not compatible:
            return unresolved("Определения различаются. Эксперту нужно проверить эквивалентность формулировок.",
                              "uncertain_authority" if uncertain_priority else "wording_interpretation")
        modal = {"must": "обязательно", "may": "разрешено", "optional": "можно не выполнять",
                 "must_not": "запрещено"}
        if category == "modality" and (expected not in modal or actual not in modal):
            return unresolved("Не удалось однозначно определить обязательность действия.")
        if category == "modality":
            compatible = compatible or (expected == "may" and actual == "must")
            if expected == "may" and actual == "optional":
                return unresolved("Разрешение действия и разрешение пропустить его требуют уточнения.")
        target_label = modal.get(actual, actual)
        expected_label = modal.get(expected, expected)
    elif equivalent_unspecified_limits((target.claim, *(f.claim for f in decisive))):
        wording = target.claim.limit_wording
        uncertain = ranked and not equivalent_unspecified_limits((target.claim, *(f.claim for f in applicable_general)))
        review = policy.assess(category, "compatible", "uncertain_authority" if uncertain else "")
        return Finding(case, "compatible", rule, None, evidence,
                       f"Обе стороны одинаково формулируют предел «{wording}» и задают равную величину.",
                       category, "info", "high", expert_review=review,
                       basis_indices=tuple(i for i, e in enumerate(evidence) if any(e == f.evidence for f in decisive)),
                       priority_documents=priority_documents)
    else:
        try:
            observed = Limit.of(target.claim)
            limits = []
            for fact in decisive:
                limit = Limit.of(fact.claim)
                if limit.dimension == "ticks" and observed.dimension == "time":
                    factors = [Limit.of(c.claim) for c in calibration if c.evidence.doc_id == fact.evidence.doc_id]
                    if (not factors or any(c.dimension != "time" or c.operator != "eq" or c.value <= 0
                                           or c.value != factors[0].value for c in factors)):
                        return unresolved("Не указана однозначная длительность одного такта.")
                    factor = factors[0]
                    limit = replace(limit, dimension="time", value=limit.value * factor.value,
                                    label=f"{limit.label} при длительности такта {factor.label}", unit=factor.unit)
                limits.append(limit)
        except ValueError as error:
            if any(c.operator == "unknown" for c in (target.claim, *(f.claim for f in decisive))):
                finding = unresolved(str(error), "wording_interpretation",
                                     "Это точное значение, верхняя или нижняя граница? Какой пункт это уточняет?")
                basis = {f.evidence for f in (*applicable_general, *positive)}
                return replace(finding, basis_indices=tuple(i for i, e in enumerate(evidence) if e in basis))
            return unresolved(str(error))
        if any(x.dimension != observed.dimension for x in limits):
            category = "units"
            return unresolved("Указаны несопоставимые единицы. Нужна связь между величинами.")
        if category == "numeric" and any(x.unit != observed.unit for x in limits):
            category = "units"
        if not consistent(limits):
            return unresolved("Требуется установить приоритет несовместимых применимых требований.", "uncertain_authority",
                              "Какой из процитированных документов имеет приоритет для данного объекта на дату проверки?")
        if ranked:
            try:
                all_limits = tuple(Limit.of(f.claim) for f in general)
                uncertain_priority = any(x.dimension != observed.dimension for x in all_limits) or not consistent(all_limits)
                if all(x.permits(observed) for x in limits):
                    uncertain_priority |= not all(x.permits(observed) for x in all_limits)
            except ValueError:
                uncertain_priority = True
        compatible = all(x.permits(observed) for x in limits)
        target_label = observed.label
        expected_label = " и ".join(dict.fromkeys(x.label for x in limits))
        exact = next((x for x in limits if x.operator == "eq"), None)
        if exact and exact.dimension == "calendar" and exact.value.denominator == 1:
            recommendation = int(exact.value)
    verdict = "compatible" if compatible else "conflict"
    expected_sentence = expected_label.rstrip(".") + "."
    reason = f"В инструкции {target_label}, {basis} задаёт {expected_sentence}"
    proposal = None if compatible else f"Привести пункт к условию: {expected_sentence}"
    if parameter == MAINTENANCE_FORM:
        reason = ("Периодичность осмотра совпадает. Оба пункта требуют осмотра на каждой еженедельной форме ТО WY-Check/8 DY."
                  if compatible else f"Программа предусматривает осмотр {target_label}. Директива требует осмотра на каждой еженедельной форме ТО WY-Check/8 DY.")
        if not compatible:
            proposal = "Привязать периодичность осмотра к каждой еженедельной форме ТО WY-Check/8 DY в пределах применимости пункта."
    if parameter.startswith(AD_ACTION_DEADLINE):
        action = parameter.removeprefix(AD_ACTION_DEADLINE)
        reason = (f"Для действия «{action}» инструкция задаёт {target_label} со дня вступления директивы "
                  f"в силу. В процитированном пункте предел {expected_sentence} Сравнение касается срока "
                  "этого способа исполнения при условиях директивы.")
        for item in context:
            if item.role == "alternative_method":
                reason += f" Пункт {item.section_id} документа {item.doc_id} допускает альтернативный способ исполнения."
        if not compatible:
            proposal = f"Указать для этого действия срок {expected_label} со дня вступления директивы в силу."
    if parameter == "duration:amp_revision_after_ad_effective_date":
        reason = (f"Срок пересмотра AMP от даты вступления указанной директивы в силу: "
                  f"инструкция устанавливает {target_label}, пункт директивы задаёт {expected_sentence}")
        if not compatible:
            proposal = f"Указать для пересмотра AMP срок {expected_label} от даты вступления этой директивы в силу."
    review = policy.assess(category, verdict)
    if uncertain_priority:
        ids = ", ".join(sorted({f.evidence.doc_id for f in general}))
        review = policy.assess(category, verdict, "uncertain_authority",
                               f"Какой из документов ({ids}) имеет приоритет для этого требования на дату проверки?")
    basis = {fact.evidence for fact in decisive}
    return Finding(case, verdict, rule, recommendation if not compatible else None, evidence,
                   reason, category, "info" if compatible else "medium", "high", proposal, review,
                   basis_indices=tuple(i for i, item in enumerate(evidence) if item in basis), priority_documents=priority_documents)
