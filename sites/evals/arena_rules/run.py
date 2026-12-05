"""Проверка локального CLI на подготовленных TXT. Эталон читает только этот процесс."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ARENA = Path(__file__).resolve().parent
PROJECT = ARENA.parents[1]
FIELDS = ("type", "severity", "confidence")
SECTION = re.compile(r"^(\d+(?:\.\d+)*)\.\s+(.+)$", re.M)
AMBIGUITY = re.compile(r"неоднознач|несколько редакци|конкурирующ|ambiguous|одинаков.{0,30}дат", re.I)


def sources(folder):
    result = {}
    for path in folder.glob("*.txt"):
        lines = path.read_text(encoding="utf-8")
        assert "created_for_testing: true" in lines, path
        doc = re.search(r"^doc_id: (.+)$", lines, re.M)[1]
        version = re.search(r"^version: (.+)$", lines, re.M)[1]
        header = lines[:SECTION.search(lines).start()]
        effective = re.search(r"^effective_from: (.+)$", lines, re.M)[1]
        result[path.name] = doc, version, dict(SECTION.findall(lines)), header, effective
    return result


def call(args):
    command = [sys.executable, "-B", "-m", "agent", *map(str, args)]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(command, cwd=PROJECT, env=env, text=True, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None, "Истекло 60 секунд"
    if proc.returncode:
        return None, f"exit {proc.returncode}: {proc.stderr.strip() or proc.stdout[-400:]}"
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        return None, f"Некорректный JSON: {exc}"
    if not isinstance(data, dict):
        return None, "Ожидался JSON-объект"
    return data, ""


def address(item):
    return f"{Path(str(item.get('source_file', ''))).name}#{item.get('section_id', '')}"


def targets(finding):
    return [address(e) for e in finding.get("evidence", []) if e.get("role") == "target_instruction"]


def evidence_errors(evidence, corpus, date):
    errors = []
    for e in evidence:
        pos = address(e)
        source = corpus.get(Path(str(e.get("source_file", ""))).name)
        if not source or not e.get("role"):
            errors.append(f"{pos}: неизвестный файл или пустая роль")
            continue
        doc, version, sections, header, effective = source
        if effective > date:
            errors.append(f"{pos}: использована будущая редакция")
        if (e.get("doc_id"), str(e.get("version"))) != (doc, version):
            errors.append(f"{pos}: неверный документ или редакция")
        sid = e.get("section_id")
        text = sections.get(sid, "")
        if sid == "@edition":
            text = header
        if str(sid).startswith("абзац-") and str(sid)[6:].isdigit():
            index = int(sid[6:]) - 1
            header_lines = header.splitlines()
            text = header_lines[index] if 0 <= index < len(header_lines) else ""
        quote = e.get("quote")
        if not isinstance(quote, str) or not quote.strip() or quote not in text:
            errors.append(f"{pos}: цитата отсутствует в указанном пункте")
        elif re.search(r"\d+ месяц", text) and not re.search(r"\d+ месяц", quote):
            errors.append(f"{pos}: цитата опускает значение срока")
    return errors


def diagnosis(finding):
    return " ".join(str(finding.get(k, "")) for k in ("reason", "type", "rule_id", "proposal"))


def check_row(row, finding):
    verdict = row["verdict"]
    if verdict == "reference_issue":
        valid = (finding.get("verdict") in ("needs_expert", "conflict")
                 and re.search(r"ссыл|редакци|пункт|reference", diagnosis(finding), re.I))
    else:
        valid = finding.get("verdict") == verdict
    errors = [] if valid else [f"ожидалось {verdict}, получено {finding.get('verdict')}"]
    if verdict in ("conflict", "needs_expert") and finding.get("recommended_months") != row["months"]:
        errors.append(f"ожидался срок {row['months']}, получен {finding.get('recommended_months')}")
    if row.get("mentions") and row["mentions"].casefold() not in diagnosis(finding).casefold():
        errors.append(f"не названо основание {row['mentions']}")
    refs = {address(e) for e in finding.get("evidence", []) if e.get("role") != "target_instruction"}
    missing = set(row["basis"]) - refs
    if missing:
        errors.append("нет доказательств " + ", ".join(sorted(missing)))
    return errors


def inspect_state(output, expected, corpus, date):
    errors = []
    if not isinstance(output.get("coverage"), dict) or not output["coverage"]:
        errors.append("нет отчёта coverage")
    findings = output.get("findings")
    if not isinstance(findings, list):
        return ["нет массива findings", *errors]
    by_target = {}
    for f in findings:
        for field in FIELDS:
            value = f.get(field)
            if value is None or value == "" or isinstance(value, (dict, list, bool)):
                errors.append(f"{f.get('case_id')}: некорректное поле {field}")
        errors.extend(evidence_errors(f.get("evidence", []), corpus, date))
        points = targets(f)
        if len(points) != 1:
            errors.append(f"{f.get('case_id')}: число целевых цитат {len(points)}")
        for point in set(points):
            by_target.setdefault(point, []).append(f)
    extra = by_target.keys() - {row["target"] for row in expected}
    errors.extend(f"{point}: лишняя находка" for point in sorted(extra))
    for row in expected:
        point = row["target"]
        cards = by_target.get(point, [])
        if len(cards) != 1:
            errors.append(f"{point}: ожидалась одна карточка, получено {len(cards)}")
        for card in cards:
            errors.extend(f"{point}: {e}" for e in check_row(row, card))
    return errors


def check_alerts(data, expected, previous, current):
    alerts = data.get("alerts")
    if not isinstance(alerts, list):
        return ["нет массива alerts"]
    errors = []
    actual = []
    for alert in alerts:
        before, after = alert.get("before"), alert.get("after")
        if not isinstance(before, dict) or not isinstance(after, dict):
            errors.append("нет карточек before/after")
            continue
        point = targets(after)
        if len(point) != 1:
            errors.append("after: нет единственной целевой инструкции")
            continue
        actual.extend(point)
        if (not alert.get("reason") or not alert.get("case_id")
                or any(f.get("case_id") != alert["case_id"] for f in (before, after))):
            errors.append(f"{point[0]}: причина или адрес алерта")
        if targets(before) != point or before not in previous or after not in current:
            errors.append(f"{point[0]}: before/after отличаются от фактических находок этих дат")
    if Counter(actual) != Counter(expected):
        errors.append(f"ожидались алерты {sorted(expected)}, получены {sorted(actual)}")
    return errors


def canonical(items):
    return sorted(json.dumps(item, ensure_ascii=False, sort_keys=True) for item in items)


def run_suite(suite):
    spec = json.loads((suite / "oracle.json").read_text(encoding="utf-8"))
    report = {}
    for name, scenario in spec.items():
        folder = suite / name
        corpus = sources(folder)
        states = {}
        for date, expected in scenario["states"].items():
            data, err = call(["analyze", folder, "--analysis-date", date])
            key = f"{name}/analyze/{date}"
            if err:
                tie = scenario.get("tie")
                explicit = tie and err.startswith("exit 2:") and tie in err and AMBIGUITY.search(err)
                report[key] = [] if explicit else [err]
                continue
            states[date] = data.get("findings", [])
            report[key] = inspect_state(data, expected, corpus, date)
            if scenario.get("tie"):
                notices = json.dumps(data.get("warnings", []), ensure_ascii=False) + " ".join(
                    diagnosis(f) for f in states[date])
                if scenario["tie"] not in notices or not AMBIGUITY.search(notices):
                    report[key].append("не указано, что выбор редакции неоднозначен")
        for start, end, alerts in scenario["transitions"]:
            args = ["revisions", folder, folder, "--old-date", start, "--new-date", end, "--verify-full"]
            key = f"{name}/revisions/{start}_{end}"
            data, err = call(args)
            if err:
                report[key] = [err]
                continue
            issues = inspect_state(data, scenario["states"][end], corpus, end)
            if data.get("equivalent") is not True:
                issues.append("CLI не подтвердил эквивалентность")
            if start not in states or end not in states:
                issues.append("нет независимого полного снимка для сверки")
            elif canonical(data.get("findings", [])) != canonical(states[end]):
                issues.append("выборочные findings отличаются от analyze")
            issues.extend(check_alerts(data, alerts, states.get(start, []), states.get(end, [])))
            if start != end:
                repeat, err = call(args)
                if err or any(canonical(data.get(k, [])) != canonical(repeat.get(k, []))
                              for k in ("findings", "alerts")):
                    issues.append("расхождение при повторном запуске CLI" + (": " + err if err else ""))
            report[key] = issues
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["open", "holdout"])
    args = parser.parse_args()
    result = run_suite(ARENA / args.suite)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    sys.exit(int(any(result.values())))
