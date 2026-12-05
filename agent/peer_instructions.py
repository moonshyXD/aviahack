"""Find incompatible limits among instructions with the same grounded scope."""

from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from itertools import combinations
import json

from .constraints import Limit, consistent
from .domain import Finding
from .norms import norm_scope


def peer_findings(candidates, policy):
    groups = defaultdict(list)
    for claim, target, contexts in candidates:
        scope = norm_scope(claim, kind="instruction", verified_context=True)
        if scope is None or claim.excluded_variants or claim.exception_references:
            continue
        try:
            indefinite = claim.operator == "unknown" and claim.limit_wording
            limit = Limit.of(replace(claim, operator="eq") if indefinite else claim)
        except ValueError:
            continue
        groups[(*scope, limit.dimension, claim.limit_wording if indefinite else "")].append((target, limit, contexts))

    for scope, rows in groups.items():
        ambiguous = bool(scope[-1])
        if len({target.doc_id for target, _, _ in rows}) < 2:
            continue
        compatible = consistent(tuple(limit for _, limit, _ in rows))
        if compatible and not ambiguous:
            continue
        rows.sort(key=lambda row: row[0].address)
        pairs = [(i, j) for (i, (a, x, _)), (j, (b, y, _)) in combinations(enumerate(rows), 2)
                 if a.doc_id != b.doc_id and (compatible or not consistent((x, y)))]
        if not pairs:
            continue
        participants = sorted({i for pair in pairs for i in pair})
        indices = {index: position for position, index in enumerate(participants)}
        evidence = tuple(replace(rows[i][0], role="peer_instruction") for i in participants)
        contexts = tuple(dict.fromkeys(e for i in participants for e in rows[i][2]))
        conflicts = tuple((indices[a], indices[b]) for a, b in pairs)
        docs = sorted({e.doc_id for e in evidence})
        case_id = "peers-" + sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()
        a, b = pairs[0]
        left, right = rows[a], rows[b]
        reason = (f"Инструкции задают несовместимые ограничения: {left[0].doc_id} п. {left[0].section_id} "
                  f"({left[1].label}) и {right[0].doc_id} п. {right[0].section_id} ({right[1].label}). "
                  "Для проверки по регламенту требуется нормативное основание.")
        category = "dates" if scope[1].startswith(("interval", "duration:")) or scope[-2] in {"calendar", "date"} else "numeric"
        if category == "numeric" and len({rows[i][1].unit for i in participants}) > 1:
            category = "units"
        question = f"Какой документ из числа {', '.join(docs)} действует в этих условиях и чем установлен его приоритет?"
        verdict, rule, cause, severity = "conflict", "peer_instructions", "uncertain_authority", "medium"
        if ambiguous and compatible:
            verdict, rule, cause, severity = "compatible", "peer_bound", "insufficient_evidence", "info"
            reason = "Формулировка предела и величина в инструкциях совпадают. Нормативное основание для проверки отсутствует."
            question = "Какой регламент устанавливает этот предел?"
        elif ambiguous:
            verdict, rule, cause, severity = "needs_expert", "peer_bound", "wording_interpretation", "review"
            reason = "Инструкции приводят разные величины для одного предела. Из формулировки неясно направление границы."
            question = "Это точное значение, верхняя или нижняя граница? Какой пункт это уточняет?"
        yield Finding(case_id, verdict, rule, None, evidence + contexts, reason, category,
                      severity, "high" if verdict != "needs_expert" else "low",
                      expert_review=policy.assess(category, verdict, cause, question),
                      requirement_id=case_id, object_id=scope[0], comparison_pairs=conflicts,
                      basis_indices=tuple(b for a, b in conflicts if a == 0))
