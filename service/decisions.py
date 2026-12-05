"""Editorial decisions refer to findings of one immutable analysis."""
import re
from dataclasses import dataclass
from uuid import UUID

from .domain import Invalid, Missing


@dataclass(frozen=True)
class Decision:
    operation_id: UUID
    case_id: str
    action: str
    previous_id: UUID | None
    wording: str | None


def proposed_wording(finding, original):
    if finding["verdict"] != "conflict":
        return ""
    proposal = finding.get("proposal") or ""
    months = finding.get("recommended_months")
    if type(months) is int and proposal in {"", f"Привести пункт к условию: = {months} мес."}:
        last = months % 10
        unit = ("месяцев" if 11 <= months % 100 <= 14 else "месяц" if last == 1
                else "месяца" if 2 <= last <= 4 else "месяцев")
        interval = re.compile(r"(\bинтервал контроля:\s*)\d+\s+месяц(?:а|ев)?\b", re.I)
        if len(interval.findall(original)) == 1:
            return interval.sub(lambda m: f"{m[1]}{months} {unit}", original)
        return f"Указать срок {months} {unit}."
    condition = re.fullmatch(r"Привести пункт к условию: ([≤≥=]) (\d+(?:[.,]\d+)? [^ .]+)\.", proposal)
    if condition:
        operator = {"≤": "не более ", "≥": "не менее ", "=": ""}[condition[1]]
        return f"Указать в пункте значение {operator}{condition[2]}."
    return proposal


def review_case(finding):
    sources = finding["evidence"]
    target = next((e for e in sources if e["role"] == "target_instruction"), sources[0] if sources else {})
    proposal = proposed_wording(finding, target.get("quote", ""))
    review = finding.get("expert_review") or {}
    actions = []
    if finding["verdict"] == "conflict" and proposal:
        actions = ["accepted", "rejected", "modified"]
    if finding["verdict"] in {"conflict", "needs_expert"} or review.get("required"):
        actions.append("referred")
    return dict(case_id=finding["case_id"], source_file=target.get("source_file", ""),
                doc_id=target.get("doc_id", ""), section_id=target.get("section_id", ""),
                version=target.get("version", ""), original_text=target.get("quote", ""),
                proposal=proposal, question=review.get("question") or "", actions=actions)


def decision_content(command, findings, previous, accepted_wording=None):
    finding = next((f for f in findings if f["case_id"] == command.case_id), None)
    if finding is None:
        raise Missing("Пункт не найден в этой сверке.")
    case = review_case(finding)
    if command.action not in case["actions"]:
        raise Invalid("Это действие недоступно для выбранного пункта.")
    before = previous["after_text"] if previous else case["original_text"]
    after = {"accepted": accepted_wording or case["proposal"], "rejected": case["original_text"],
             "modified": command.wording, "referred": before}[command.action]
    return {k: case[k] for k in ("source_file", "doc_id", "section_id", "version", "original_text", "proposal")} | {
        "before_text": before, "after_text": after,
        "question": (case["question"] or "Подтвердите применимость правила к этому пункту.") if command.action == "referred" else "",
    }
