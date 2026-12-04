"""Immutable facts and deterministic calendar-month rules for the v1 grammar."""

from dataclasses import dataclass
from typing import Literal

Kind = Literal["instruction", "general", "exception", "denial", "unknown"]


@dataclass(frozen=True, order=True)
class Address:
    doc_id: str
    section_id: str


@dataclass(frozen=True)
class Claim:
    kind: Kind
    object_id: str = ""
    variant: str = ""
    months: int | None = None
    references: tuple[str, ...] = ()
    quote: str = ""

    def covers(self, instruction: "Claim") -> bool:
        return self.object_id == instruction.object_id and (
            not self.variant or self.variant == instruction.variant
        )


@dataclass(frozen=True)
class Evidence:
    doc_id: str
    version: str
    section_id: str
    quote: str
    role: str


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


def compare_interval(
    target: SourceFact,
    general: tuple[SourceFact, ...],
    exceptions: tuple[SourceFact, ...],
    gaps: tuple[str, ...],
) -> Finding:
    evidence = tuple(fact.evidence for fact in (target, *general, *exceptions))
    case = target.evidence.section_id

    def unresolved(reason: str) -> Finding:
        return Finding(case, "needs_expert", "missing_evidence", None, evidence, reason)

    if target.claim.months is None:
        return unresolved("Требуется точный срок инструкции в календарных месяцах.")
    if gaps:
        return unresolved("Уточните основание: " + ", ".join(sorted(set(gaps))))
    if not general:
        return unresolved("Требуется инструкция и применимый пункт регламента с точным сроком.")

    positive = tuple(f for f in exceptions if f.claim.kind == "exception")
    denied_docs = {f.evidence.doc_id for f in exceptions if f.claim.kind == "denial"}
    if any(f.evidence.doc_id in denied_docs for f in positive):
        return unresolved("Требуется уточнить противоречивые условия одного приложения.")

    decisive = positive or general
    values = {f.claim.months for f in decisive}
    if len(values) != 1:
        return unresolved("Требуется установить приоритет несовместимых применимых сроков.")
    months = decisive[0].claim.months
    rule = "explicit_exception" if positive else "general_interval"
    verdict = "compatible" if months == target.claim.months else "conflict"
    reason = "Действует исключение для исполнения." if positive else "Действует общий срок регламента."
    return Finding(case, verdict, rule, months if verdict == "conflict" else None, evidence, reason)
