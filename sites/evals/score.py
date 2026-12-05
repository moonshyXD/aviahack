"""Offline acceptance of a saved interval-analysis transcript."""

import argparse
import json
import sys
from pathlib import Path


ADDRESS_FIELDS = ("doc_id", "version", "section_id")


def read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def address(row):
    if isinstance(row, dict):
        parts = tuple(row.get(field) for field in ADDRESS_FIELDS)
        if all(isinstance(part, str) and part.strip() for part in parts):
            return parts
    return None


def rows(obj, key):
    if not isinstance(obj, dict) or not isinstance(obj.get(key), list):
        raise ValueError(f"{key}: expected an array")
    return obj[key]


def prepare(snapshot, gold):
    texts = {}
    locations = set()
    for section in rows(snapshot, "sections"):
        ref = address(section)
        if not ref or ref[2] in locations or not isinstance(section.get("text"), str):
            raise ValueError("invalid or duplicate section in snapshot")
        locations.add(ref[2])
        texts[ref] = section["text"]

    if not isinstance(gold, dict) or not isinstance(gold.get("sources"), dict):
        raise ValueError("gold.sources: expected an object")
    sources = {}
    for location, source in gold["sources"].items():
        if not isinstance(source, dict):
            raise ValueError(f"{location}: invalid gold source")
        ref = address(dict(source, section_id=location))
        fragments = rows(source, "required_fragments")
        if ref not in texts or not fragments or not all(
            isinstance(f, str) and f.strip() and f in texts[ref] for f in fragments
        ):
            raise ValueError(f"{location}: gold source or decisive wording absent from snapshot")
        sources[location] = (ref, fragments)

    cases = {}
    for expected in rows(gold, "cases"):
        if not isinstance(expected, dict):
            raise ValueError("invalid gold case")
        case_id = expected.get("case_id")
        if not isinstance(case_id, str) or case_id not in sources or case_id in cases:
            raise ValueError("missing, unknown or duplicate gold case_id")
        source_ids = rows(expected, "sources")
        if case_id not in source_ids or not all(isinstance(s, str) and s in sources for s in source_ids):
            raise ValueError(f"{case_id}: invalid gold source list")
        if expected.get("verdict") not in ("conflict", "compatible", "needs_expert"):
            raise ValueError(f"{case_id}: invalid gold verdict")
        if expected.get("rule_id") not in ("general_interval", "explicit_exception", "missing_evidence"):
            raise ValueError(f"{case_id}: invalid gold rule")
        months = expected["recommended_months"]
        if months is not None and type(months) is not int:
            raise ValueError(f"{case_id}: invalid gold value")
        if "compatible_months" in expected and (
            expected["verdict"] != "compatible" or type(expected["compatible_months"]) is not int
        ):
            raise ValueError(f"{case_id}: invalid alternative value for compatible intervals")
        cases[case_id] = expected
    if not cases:
        raise ValueError("empty gold cases")
    return texts, sources, cases


def check_trace(trace, texts, errors):
    reads = set()
    for index, event in enumerate(trace):
        ref = address(event)
        if ref not in texts:
            errors.append(f"trace[{index}]: unknown source {ref}")
        elif not isinstance(event.get("tool"), str) or not event["tool"].strip():
            errors.append(f"trace[{index}]: missing read tool")
        else:
            reads.add(ref)
    return reads


def check_evidence(items, expected, sources, texts, reads, errors):
    case_id = expected["case_id"]
    required = dict(sources[s] for s in expected["sources"])
    quotes = {ref: set() for ref in required}
    for index, item in enumerate(items):
        ref = address(item)
        where = f"{case_id}.evidence[{index}]"
        if ref not in texts:
            errors.append(f"{where}: unknown source {ref}")
            continue
        if ref not in required:
            errors.append(f"{where}: wrong source for this case {ref}")
            continue
        quote = item.get("quote")
        if not isinstance(quote, str) or not quote.strip() or quote not in texts[ref]:
            errors.append(f"{where}: quote is empty or not verbatim at {ref}")
            continue
        if quote in quotes[ref]:
            errors.append(f"{where}: duplicate citation at {ref}")
        quotes[ref].add(quote)
    supported = 0
    for ref, fragments in required.items():
        missing = [f for f in fragments if not any(f in q for q in quotes[ref])]
        if missing:
            errors.append(f"{case_id}: missing decisive wording at {ref}: {missing}")
        if ref not in reads:
            errors.append(f"{case_id}: no recorded read of {ref}")
        if not missing and ref in reads:
            supported += 1
    return supported


def evaluate(transcript, texts, sources, cases):
    errors = []
    try:
        findings = rows(transcript, "findings")
        trace = rows(transcript, "trace")
    except ValueError as exc:
        return {"passed": False, "errors": [str(exc)]}
    reads = check_trace(trace, texts, errors)
    seen = set()
    supported = 0
    for index, finding in enumerate(findings):
        case_id = finding.get("case_id") if isinstance(finding, dict) else None
        if not isinstance(case_id, str) or case_id not in cases:
            errors.append(f"findings[{index}]: unknown case_id {case_id!r}")
            continue
        if case_id in seen:
            errors.append(f"findings[{index}]: duplicate case_id {case_id}")
            continue
        seen.add(case_id)
        expected = cases[case_id]
        for field in ("rule_id", "verdict"):
            if finding.get(field) != expected[field]:
                errors.append(f"{case_id}.{field}: expected {expected[field]!r}, got {finding.get(field)!r}")
        actual = finding.get("recommended_months")
        allowed = [expected["recommended_months"]]
        if "compatible_months" in expected:
            allowed.append(expected["compatible_months"])
        if (actual is not None and type(actual) is not int) or actual not in allowed:
            errors.append(f"{case_id}.recommended_months: expected one of {allowed}, got {actual!r}")
        try:
            items = rows(finding, "evidence")
        except ValueError as exc:
            errors.append(f"{case_id}.{exc}")
            items = []
        supported += check_evidence(items, expected, sources, texts, reads, errors)
    for case_id in sorted(cases.keys() - seen):
        errors.append(f"missing finding: {case_id}")
    return {
        "passed": not errors,
        "expected_findings": len(cases),
        "received_findings": len(findings),
        "required_sources_across_cases": sum(len(c["sources"]) for c in cases.values()),
        "supported_sources_across_cases": supported,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("input", "gold", "transcript"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        texts, sources, cases = prepare(read_json(args.input), read_json(args.gold))
        transcript = read_json(args.transcript)
    except (OSError, ValueError, KeyError) as exc:
        print(f"score: {exc}", file=sys.stderr)
        return 2
    report = evaluate(transcript, texts, sources, cases)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
