"""Recalculate the frozen document arena using only the public CLI and its JSON."""

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
BASE = {"units": .15, "revision": .25, "numeric": .40, "dates": .45,
        "terminology": .65, "modality": .75}


def read_expected():
    for line in (HERE / "frozen.sha256").read_text().splitlines():
        digest, filename = line.split("  ", 1)
        if hashlib.sha256((HERE / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Контрольная сумма изменилась: {filename}")
    with (HERE / "oracle.tsv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    labels = {(r["pack"], r["doc_id"] + "/" + r["item_id"]): r for r in rows}
    if len(labels) != len(rows):
        raise ValueError("Повтор идентификатора в разметке")
    return labels


def read_findings(pack, saved):
    if saved:
        return json.loads((HERE / "first" / f"{pack}.json").read_bytes())["findings"]
    command = [sys.executable, "-B", "-m", "agent", "analyze", str(HERE / "packs" / pack),
               "--analysis-date", "2026-10-01"]
    return json.loads(subprocess.check_output(command, cwd=PROJECT))["findings"]


def check_formula(f):
    review = f["expert_review"]
    reason, score = review["reason_code"], review["score"]
    if reason == "verified_match" and f["verdict"] == "compatible":
        expected = 0.0
    elif reason == f"conflict_{f['type']}" and f["verdict"] == "conflict":
        expected = BASE[f["type"]]
    elif reason in {"different_parameter", "insufficient_evidence", "unknown_scope", "unknown_priority", "uncertain_scope"}:
        expected = max(.70, BASE[f["type"]])
    else:
        return False
    threshold = {"expert-review-v1": .60, "expert-review-v2": .5775, "expert-review-v3": .4575}.get(review["policy_version"])
    return (score == expected and review["threshold"] == threshold
            and review["required"] is (score >= threshold))


def summarize(labels, findings, threshold):
    counts = Counter()
    for key, row in labels.items():
        routed = any(f["expert_review"]["score"] >= threshold for f in findings.get(key, []))
        human = row["need_human"] == "1"
        counts[("T" if routed == human else "F") + ("P" if routed else "N")] += 1
    tp, fp, tn, fn = (counts[k] for k in ("TP", "FP", "TN", "FN"))
    return dict(threshold=threshold, TP=tp, FP=fp, TN=tn, FN=fn,
                precision=tp / (tp + fp) if tp + fp else None,
                recall=tp / (tp + fn) if tp + fn else None,
                routed=(tp + fp) / len(labels))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", action="store_true", help="Оценить сохранённый первый ответ")
    labels = read_expected()
    findings = {}
    saved = parser.parse_args().first
    for pack in sorted({key[0] for key in labels}):
        for finding in read_findings(pack, saved):
            findings.setdefault((pack, finding["case_id"]), []).append(finding)

    missing = sorted(labels.keys() - findings.keys())
    extra = sorted(findings.keys() - labels.keys())
    duplicates = {str(k): len(v) - 1 for k, v in findings.items() if len(v) > 1}
    bad_formula = [k for k, items in findings.items() for f in items if not check_formula(f)]
    print(json.dumps(dict(expected=len(labels), cards=sum(map(len, findings.values())),
                          covered=len(labels) - len(missing), missing=missing, extra_ids=extra,
                          duplicate_cards=duplicates, formula_failures=bad_formula,
                          metrics=[summarize(labels, findings, t) for t in ((.50, .60) if saved else (.4575,))]),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
