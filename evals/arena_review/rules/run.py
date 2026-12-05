"""Run from repo root with python3 -B evals/arena_review/rules/run.py."""

import json
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from scenarios import CASES, WEIGHTS, instruction, norm
from agent.__main__ import snapshot, transcript
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer

DAY = "2026-04-01"
KNOWLEDGE = read_knowledge(ROOT / "docs/agent")
POLICY = KNOWLEDGE.review_policy


def form_checks():
    rows = []
    for category, weight in WEIGHTS.items():
        probes = [("match", "compatible", "", 0),
                  ("conflict", "conflict", "", weight),
                  ("missing", "needs_expert", "", max(.70, weight)),
                  ("scope", "needs_expert", "uncertain_scope", max(.70, weight)),
                  ("rank_match", "compatible", "uncertain_authority", max(.70, weight)),
                  ("rank_conflict", "conflict", "uncertain_authority", max(.70, weight))]
        for name, verdict, cause, expected in probes:
            rows.append((category, name, POLICY.assess(category, verdict, cause), expected))
        for value in (0., nextafter(POLICY.threshold, 0), POLICY.threshold, nextafter(POLICY.threshold, 1), POLICY.scale_max):
            p = replace(POLICY, base_scores={**WEIGHTS, category: value})
            rows.append((category, f"base={value!r}", p.assess(category, "conflict"), value))
    results = []
    for category, name, review, expected in rows:
        wanted = expected >= POLICY.threshold
        ok = (review.score == expected and review.required == wanted and review.threshold == POLICY.threshold
              and bool(review.question) == wanted and bool(review.reason_code)
              and review.policy_version == POLICY.version)
        results.append(dict(category=category, name=name, ok=ok, expected=expected,
                            actual=review.score, required=review.required))
    return results


class ReverseSearch(ScopeSearch):
    def search(self, instruction):
        return tuple(reversed(super().search(instruction)))


def execute(documents, mode):
    with TemporaryDirectory(dir=HERE) as scratch:
        directory = Path(scratch)
        ordered = tuple(reversed(documents)) if mode == "reverse-files" else documents
        for index, content in enumerate(ordered):
            (directory / f"source-{index}.txt").write_text(content, encoding="utf-8")
        if mode == "reverse-search":
            src = snapshot(directory, DAY)
            run = Analyzer(KNOWLEDGE, GrammarExtractor(), ReverseSearch).analyze(src)
            report = transcript(run, src)
        else:
            cli = [sys.executable, "-B", "-m", "agent", "analyze", str(directory), "--analysis-date", DAY]
            report = json.loads(subprocess.check_output(cli, cwd=ROOT, text=True))
        for finding in report["findings"]:
            for evidence in finding["evidence"]:
                path = directory / evidence["source_file"]
                evidence["quote_verified"] = path.is_file() and evidence["quote"] in path.read_text(encoding="utf-8")
        return report


def observations(case, report):
    findings = report["findings"]
    if [f["case_id"] for f in findings] != ["I11/1"]:
        return {"actual": None, "required": None, "findings": [f["case_id"] for f in findings],
                "violations": ["report_membership"]}
    f = findings[0]
    review = f["expert_review"]
    roles = {(e["doc_id"], e["role"]) for e in f["evidence"]}
    required = review["required"]
    score = review["score"]
    checks = {
        "verdict": f["verdict"] == case.verdict,
        "type": case.category is None or f["type"] == case.category,
        "score_from_facts": score == case.score,
        "route_from_facts": required == (case.score >= POLICY.threshold),
        "route_from_score": required == (score >= POLICY.threshold),
        "shape": (0 <= score <= 1 and review["threshold"] == POLICY.threshold
                  and bool(review["question"]) == required and bool(review["reason_code"])
                  and review["policy_version"] == POLICY.version),
        "roles": set(case.roles) <= roles,
        "quotes": bool(f["evidence"]) and all(e["quote"] and e["quote_verified"] for e in f["evidence"]),
    }
    if case.name == "explicit_source_over_decoy":
        checks["no_decoy"] = all(doc != "S31" for doc, role in roles)
    evidence = sorted((e["doc_id"], e["section_id"], e["version"], e["role"], e["quote"]) for e in f["evidence"])
    unprocessed = [(item["doc_id"], item["section_id"]) for item in report["coverage"]["unprocessed"]]
    return dict(unprocessed=unprocessed, dependencies=report["dependencies"][f["case_id"]],
                actual=[f["verdict"], f["type"], score], required=required, reason=review["reason_code"],
                question=review["question"], evidence=evidence, violations=[key for key, ok in checks.items() if not ok])


def main():
    formal = form_checks()
    rows = []
    matrix = Counter(dict.fromkeys(("TP", "FN", "FP", "TN"), 0))
    for case in CASES:
        variants = [observations(case, execute(case.documents, mode))
                    for mode in ("cli", "reverse-files", "reverse-search")]
        first = variants[0]
        if first["required"] is not None:
            decision = ("T" if case.human == first["required"] else "F") + ("P" if first["required"] else "N")
            matrix[decision] += 1
        rows.append(dict(name=case.name, expected=[case.verdict, case.category, case.score], human=case.human,
                         order_ok=[v == first for v in variants[1:]], **first))
    batch = execute((instruction("Зазор 10 мм.\n2. Зазор 11 мм.\n3. Зазор 8 мм."),
                     norm("Зазор не более 10 мм.")), "cli")
    membership = [(f["case_id"], f["verdict"], f["expert_review"]["score"]) for f in batch["findings"]]
    report_ok = membership == [("I11/1", "compatible", 0), ("I11/2", "conflict", .40), ("I11/3", "compatible", 0)]
    summary = dict(formal=len(formal), formal_fail=sum(not r["ok"] for r in formal),
                   formal_triggered=sum(r["required"] for r in formal), cases=len(rows),
                   case_fail=sum(bool(r["violations"]) for r in rows),
                   triggers=sum(r["required"] is True for r in rows), human_matrix=dict(matrix),
                   invariants=dict(Counter(v for r in rows for v in r["violations"])),
                   order_comparisons=2 * len(rows), order_fail=sum(r["order_ok"].count(False) for r in rows),
                   report_membership=membership, report_ok=report_ok, knowledge_sha256=KNOWLEDGE.fingerprint)
    print(json.dumps(dict(summary=summary, formal=formal, cases=rows), ensure_ascii=False, indent=2))
    return int(bool(summary["formal_fail"] or summary["case_fail"] or summary["order_fail"] or not report_ok))


if __name__ == "__main__":
    sys.exit(main())
