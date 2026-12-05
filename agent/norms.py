"""Compare scalar requirements from different documents in the same scope."""

from .constraints import Limit, consistent, equivalent_unspecified_limits
from .domain import Claim, Finding, SourceFact
from .review import ReviewPolicy


def norm_scope(claim: Claim, *, kind: str = "general", verified_context: bool = False) -> tuple | None:
    if (claim.kind != kind or not claim.object_id or not claim.parameter
            or claim.aircraft_scope or claim.references or (claim.context_sections and not verified_context) or claim.ambiguous_variant
            or claim.overrides_reference or not (claim.amount or claim.months is not None)):
        return None
    if not (claim.unit or claim.months is not None or claim.parameter == "deadline"):
        return None
    return (claim.object_id, claim.parameter, claim.model, claim.variant, claim.condition.casefold(),
            tuple(sorted(claim.items)), tuple(sorted(claim.excluded_variants)))


def compare_norms(case_id: str, facts: tuple[SourceFact, ...], policy: ReviewPolicy) -> Finding:
    evidence = tuple(fact.evidence for fact in facts)
    parameter = facts[0].claim.parameter
    category = "dates" if parameter in {"interval", "deadline"} or parameter.startswith(("duration:", "interval:")) else "numeric"
    docs = ", ".join(sorted({item.doc_id for item in evidence}))
    if equivalent_unspecified_limits(tuple(f.claim for f in facts)):
        return Finding(case_id, "compatible", "norm_limits", None, evidence,
                       "Формулировка предела и его величина совпадают во всех приведённых пунктах.",
                       category, "info", "high", expert_review=policy.assess(category, "compatible"), requirement_id=case_id)
    try:
        limits = tuple(Limit.of(fact.claim) for fact in facts)
    except ValueError as exc:
        reason = str(exc)
        limits = ()
    else:
        reason = "Для сравнения требований нужны сопоставимые единицы измерения."
    if not limits or len({limit.dimension for limit in limits}) != 1:
        return Finding(case_id, "needs_expert", "norm_limits", None, evidence, reason, "units",
                       expert_review=policy.assess("units", "needs_expert"), requirement_id=case_id)
    if category == "numeric" and len({limit.unit for limit in limits}) > 1:
        category = "units"
    details = ", ".join(f"{fact.evidence.doc_id} п. {fact.evidence.section_id} — {limit.label}"
                        for fact, limit in zip(facts, limits)).rstrip(".")
    if consistent(limits):
        return Finding(case_id, "compatible", "norm_limits", None, evidence,
                       f"Требования можно выполнить одновременно: {details}.", category, "info", "high",
                       expert_review=policy.assess(category, "compatible"), requirement_id=case_id)

    reason = f"Требования к одному объекту и параметру несовместимы: {details}."
    priorities = [fact.claim.priority for fact in facts]
    top = max(priorities)
    if min(priorities) > 0 and min(priorities) < top:
        governing = tuple((fact, limit) for fact, limit in zip(facts, limits) if fact.claim.priority == top)
        if consistent(tuple(limit for _, limit in governing)):
            basis = ", ".join(f"{fact.evidence.doc_id} п. {fact.evidence.section_id} ({limit.label})"
                              for fact, limit in governing)
            return Finding(case_id, "conflict", "norm_priority", None, evidence, reason, category, "medium", "high",
                           f"Привести подчинённые требования в соответствие с {basis}.",
                           policy.assess(category, "conflict"), case_id,
                           priority_documents=tuple(sorted({fact.evidence.doc_id for fact, _ in governing})))

    question = f"Какое из требований ({docs}) действует для этого объекта и на каком основании?"
    return Finding(case_id, "conflict", "norm_limits", None, evidence, reason, category, "medium", "high",
                   expert_review=policy.assess(category, "conflict", "uncertain_authority", question),
                   requirement_id=case_id)
