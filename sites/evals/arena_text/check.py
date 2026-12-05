"""Проверка ответа CLI по независимой разметке синтетических TXT."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TYPES = {"dates", "numeric", "units", "revision", "terminology", "modality"}


def load_suite(folder):
    suite = json.loads((folder / "oracle.json").read_text(encoding="utf-8"))
    for doc in suite["documents"].values():
        source = (folder / "documents" / doc["file"]).read_bytes().decode(doc["encoding"])
        for section, text in doc["sections"].items():
            if f"{section}. {text}\n" not in source:
                raise ValueError(f"{doc['file']}/{section}: разметка расходится с TXT")
    return suite


def supplied_file_matches(value, document_path):
    if not isinstance(value, str) or not value:
        return False
    path = Path(value)
    if path == Path(document_path.name):
        return True
    return path.resolve() == document_path.resolve()


def inspect_evidence(evidence, documents, paths, errors):
    located = defaultdict(list)
    for item in evidence:
        if not isinstance(item, dict):
            errors.append("evidence: ожидается объект")
            continue
        doc_id, section = item.get("doc_id"), item.get("section_id")
        key = f"{doc_id}/{section}"
        doc = documents.get(doc_id) if isinstance(doc_id, str) else None
        if doc is None or not isinstance(section, str) or section not in doc["sections"]:
            errors.append(f"{key}: неизвестный адрес цитаты")
            continue
        if str(item.get("version")) != doc["version"]:
            errors.append(f"{key}: редакция {item.get('version')!r}")
        if not supplied_file_matches(item.get("source_file"), paths[doc_id]):
            errors.append(f"{key}: неверный source_file {item.get('source_file')!r}")
        role = item.get("role")
        if not isinstance(role, str) or not role.strip():
            errors.append(f"{key}: отсутствует роль")
            continue
        quote = item.get("quote")
        section_text = f"{section}. {doc['sections'][section]}"
        if not isinstance(quote, str) or not quote.strip() or quote not in section_text:
            errors.append(f"{key}: цитата не совпадает с исходным пунктом: {quote!r}")
            continue
        located[(key, role)].append(quote)
    return located


def contains_meaning(quotes, terms):
    combined = " ".join(" ".join(quotes).split()).casefold()
    return all(term.casefold() in combined for term in terms)


def coverage_mentions(entries, key, paths):
    doc_id, section = key.split("/")
    for row in entries:
        if isinstance(row, dict):
            if str(row.get("section_id")) != section:
                continue
            checks = []
            if "doc_id" in row:
                checks.append(row["doc_id"] == doc_id)
            if "source_file" in row:
                checks.append(supplied_file_matches(row["source_file"], paths[doc_id]))
            if checks and all(checks):
                return True
        if isinstance(row, str):
            has_section = re.search(r"(?<![\d.])" + re.escape(section) + r"(?![\d.]\d|\d)", row)
            has_doc = re.search(r"(?<!\w)" + re.escape(doc_id) + r"(?!\w)", row)
            if has_section and (has_doc or paths[doc_id].name in row):
                return True
    return False


def assess(report, suite, paths):
    errors = []
    documents = suite["documents"]
    expected = {item["target"]: item for item in suite["requirements"]}
    observations = defaultdict(list)
    if not isinstance(report, dict) or not isinstance(report.get("findings"), list):
        return ["ожидается JSON-объект с массивом findings"], {}

    for number, finding in enumerate(report["findings"], 1):
        if not isinstance(finding, dict) or not isinstance(finding.get("evidence"), list):
            errors.append(f"findings[{number}]: ожидается карточка с массивом evidence")
            continue
        evidence = finding["evidence"]
        located = inspect_evidence(evidence, documents, paths, errors)
        targets = {f"{e.get('doc_id')}/{e.get('section_id')}" for e in evidence
                   if isinstance(e, dict) and e.get("role") == "target_instruction"}
        if len(targets) != 1:
            errors.append(f"findings[{number}]: ожидался один адрес инструкции, получено {sorted(targets)}")
            continue
        target = targets.pop()
        if target not in expected:
            errors.append(f"{target}: карточка вне размеченных инструкций")
            continue
        rule = expected[target]
        if not isinstance(finding.get("case_id"), str) or not finding["case_id"].strip():
            errors.append(f"{target}: отсутствует строковый case_id")
        for field in ("severity", "confidence"):
            value = finding.get(field)
            if type(value) not in (int, float, str) or (isinstance(value, str) and not value.strip()):
                errors.append(f"{target}: отсутствует {field}")
        kind = finding.get("type")
        if not isinstance(kind, str) or kind not in TYPES or (rule["types"] and kind not in rule["types"]):
            errors.append(f"{target}: type={kind!r}, ожидается {rule['types'] or sorted(TYPES)}")
        verdict = finding.get("verdict")
        observations[target].append((verdict, kind, finding.get("severity"), finding.get("confidence")))
        if rule["verdict"] != "unprocessed" and verdict != rule["verdict"]:
            errors.append(f"{target}: {verdict!r}, ожидается {rule['verdict']}")
        if rule["verdict"] == "unprocessed" and verdict != "needs_expert":
            errors.append(f"{target}: для утраченного источника получено {verdict!r}")
        if rule["verdict"] == "needs_expert" and finding.get("recommended_months") is not None:
            errors.append(f"{target}: при неизвестной категории предложен однозначный срок")
        if not contains_meaning(located[(target, "target_instruction")], rule["target_terms"]):
            errors.append(f"{target}: цитата инструкции не содержит {rule['target_terms']}")
        basis = rule["basis"]
        if basis and not contains_meaning(located[(basis, "general_requirement")], rule["basis_terms"]):
            errors.append(f"{target}: требуется решающий текст {basis}: {rule['basis_terms']}")

    coverage = report.get("coverage")
    warnings = report.get("warnings")
    if warnings is None and isinstance(coverage, dict):
        warnings = coverage.get("warnings")
    if not isinstance(warnings, list) or not warnings:
        errors.append("warnings: у комплекта есть пункт с утраченным источником")
        warnings = []
    unprocessed = coverage.get("unprocessed") if isinstance(coverage, dict) else None
    if not isinstance(unprocessed, (int, list)) or isinstance(unprocessed, bool):
        errors.append("отсутствует coverage.unprocessed")
        unprocessed = []
    for key, rule in expected.items():
        if rule["verdict"] == "unprocessed":
            entries = unprocessed if isinstance(unprocessed, list) else warnings
            if not unprocessed or not coverage_mentions(entries, key, paths):
                errors.append(f"{key}: не указан среди неразобранных пунктов")
        elif not observations.get(key):
            errors.append(f"{key}: отсутствует результат {rule['verdict']}")
        if len(observations.get(key, [])) > 1:
            errors.append(f"{key}: несколько результатов на один пункт")
    return errors, dict(observations)


def run_variant(folder, suite, layout, temporary):
    documents = list(suite["documents"].items())
    paths = {}
    source = folder / "documents"
    destination = source if layout == "original" else temporary / layout
    if layout != "original":
        destination.mkdir()
        documents.reverse()
    for index, (doc_id, doc) in enumerate(documents):
        filename = doc["file"]
        if layout == "renamed":
            filename = f"лист_{index:02}.txt"
        paths[doc_id] = destination / filename
        if layout != "original":
            shutil.copyfile(source / doc["file"], paths[doc_id])
    command = ["python3", "-m", "agent", "analyze", str(destination),
               "--analysis-date", suite["analysis_date"]]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return ["CLI не завершил работу за 60 секунд"], {}
    if proc.returncode:
        return [f"CLI exit={proc.returncode}: {proc.stderr.decode('utf-8', 'replace').strip()}"], {}
    try:
        report = json.loads(proc.stdout)
    except (ValueError, UnicodeError) as exc:
        return [f"ответ не является JSON: {exc}"], {}
    return assess(report, suite, paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=HERE)
    args = parser.parse_args()
    folder = args.suite.resolve()
    suite = load_suite(folder)
    results = {}
    original = None
    with tempfile.TemporaryDirectory() as temp:
        for layout in ("original", "reordered", "renamed"):
            errors, observations = run_variant(folder, suite, layout, Path(temp))
            if layout == "original":
                original = observations
            elif observations != original:
                errors.append("смысл, тип, критичность или уверенность изменились при перестановке")
            results[layout] = {"errors": errors, "observed": observations}
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return int(any(result["errors"] for result in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
