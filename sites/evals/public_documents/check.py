"""Независимая сверка публичного JSON, возвращённого командой python3 -m agent."""

import csv
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DOCUMENTS = HERE / "documents"
DATES = {"before": "2026-03-31", "after": "2026-04-01"}
TYPES = {"dates", "numeric", "units", "revision", "terminology", "modality"}
SEVERITIES = {"review", "medium", "high", "info"}
CONFIDENCES = {"low", "medium", "high"}
CHANGED = {"I82/2.1", "I31/2.3"}
FRAGMENTS = {
    ("R47", "1", "1.1"): ("не реже одного раза в 6 месяцев",),
    ("R47", "1", "1.2"): ("не должна превышать 2,5 кг",),
    ("R47", "1", "1.4"): ("рекомендуется", "вправе выбрать сам"),
    ("R47", "1", "1.5"): ("обозначают одну и ту же деталь", "40 мм"),
    ("R47", "1", "1.6"): ("не позднее 30 июня 2026 года",),
    ("P26", "1", "3.2"): ("4 месяца",),
    ("P26", "2", "3.2"): ("4 месяца",),
    ("P26", "2", "@edition"): ("version: 2",),
}
TARGET_FACT = {
    "I31/2.1": "7 месяцев", "I82/2.1": "12 месяцев",
    "I31/2.2": "2500 г", "I82/2.2": "2600 г",
    "I31/2.3": "в редакции 1", "I82/2.3": "R93",
    "I31/2.4": "можно взять зелёную обложку", "I82/2.4": "ложемент длиной 4 см",
    "I31/2.5": "30 июня 2026 года", "I82/2.5": "1 июля 2026 года",
}


class Report:
    def __init__(self):
        self.counts = Counter()

    def record(self, status, label, details=""):
        self.counts[status] += 1
        print(f"{status:7} {label}", details, flush=True)

    def check(self, label, problems):
        self.record("FAIL" if problems else "PASS", label, " | ".join(problems))


def sources():
    sections = {}
    files = sorted(DOCUMENTS.glob("*"))
    if len(files) != 5 or any(path.suffix != ".txt" for path in files):
        raise ValueError("Ожидались пять TXT в каталоге документов")
    for path in files:
        contents = path.read_text(encoding="utf-8")
        if "created_for_testing: true" not in contents.splitlines():
            raise ValueError(f"{path.name}: отсутствует маркировка")
        doc, version = (re.search(rf"^{key}: (.+)$", contents, re.M)[1]
                        for key in ("doc_id", "version"))
        header = True
        for number, line in enumerate(contents.splitlines(), 1):
            point = re.match(r"^(\d+\.\d+)\. ", line)
            if point:
                header = False
                address = doc, version, point[1]
                if address in sections:
                    raise ValueError(f"Повтор адреса {address}")
                sections[address] = path.name, line
            elif header and line.strip():
                sections[doc, version, f"абзац-{number}"] = path.name, line
                if line.startswith("version: "):
                    sections[doc, version, "@edition"] = path.name, line
    return sections


def call_cli(report, label, *args):
    command = ["python3", "-m", "agent", *map(str, args)]
    try:
        result = subprocess.run(command, cwd=ROOT, timeout=60, encoding="utf-8",
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                                capture_output=True)
        if result.returncode:
            raise ValueError(f"код {result.returncode}: {result.stderr.strip()[:500]}")
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict) or not isinstance(payload.get("findings"), list):
            raise ValueError("ожидался JSON-объект с массивом findings")
        if not all(isinstance(item, dict) for item in payload["findings"]):
            raise ValueError("элемент findings не объект")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        report.record("FAIL", label, str(error))
        return None
    report.record("PASS", label)
    return payload


def case_address(item):
    return unquote(str(item.get("case_id", "")))


def validated_quotes(finding, sections):
    problems = []
    quotes = defaultdict(list)
    evidence = finding.get("evidence")
    if not isinstance(evidence, list):
        return quotes, ["нет массива evidence"]
    for entry in evidence:
        if not isinstance(entry, dict):
            problems.append("доказательство не объект")
            continue
        address = tuple(entry.get(key) for key in ("doc_id", "version", "section_id"))
        if not all(isinstance(part, str) for part in address) or address not in sections:
            problems.append(f"неизвестный адрес {address!r}")
            continue
        filename, text = sections[address]
        quote = entry.get("quote")
        source_file = Path(str(entry.get("source_file")))
        if source_file != Path(filename) and (ROOT / source_file).resolve() != DOCUMENTS / filename:
            problems.append(f"{address}: чужой или пустой source_file")
        if not isinstance(entry.get("role"), str) or not entry["role"].strip():
            problems.append(f"{address}: нет роли доказательства")
        if not isinstance(quote, str) or not quote.strip() or quote not in text:
            problems.append(f"{address}: недословная или пустая цитата")
        else:
            quotes[address].append(quote)
    return quotes, problems


def evidence_errors(finding, sections, required, target):
    quotes, problems = validated_quotes(finding, sections)
    doc, point = target.split("/")
    instruction = doc, "1", point
    for doc_id, version, points in [instruction, *required]:
        options = [(doc_id, version, point) for point in points.split("|")]
        address = next((choice for choice in options if choice in quotes), options[0])
        if address not in quotes:
            problems.append(f"нет доказательства {doc_id}/{version}/{points}")
            continue
        fragments = FRAGMENTS.get(address, ())
        if address == instruction:
            fragments = (TARGET_FACT[target],)
        if address[0] == "P26" and address[2] == "3.1":
            if doc == "I31":
                fragments = ("На исполнение А исключение не распространяется",)
            else:
                bound = "до 12 месяцев" if address[1] == "1" else "не более 9 месяцев"
                fragments = ("исполнения Б", bound)
        for fragment in fragments:
            if not any(fragment in quote for quote in quotes[address]):
                problems.append(f"{'/'.join(address)}: в цитатах нет «{fragment}»")
    return problems


def expected_types(target, expected):
    if expected == "stale_reference":
        return {"revision"}
    if target.endswith("/2.2"):
        return {"numeric", "units"}
    if target == "I82/2.4":
        return {"units", "numeric", "terminology"}
    if target == "I31/2.4":
        return {"modality"}
    if target in {"I82/2.3", "I31/2.3"}:
        return {"dates", "revision"}
    return {"dates"}


def check_row(finding, row, phase, sections):
    target, expected = row["target"], row["verdict"]
    version = "1" if phase == "before" else "2"
    required = [tuple(ref.replace("/current/", f"/{version}/").split("/"))
                for ref in row["basis"].split() if ref != "-"]
    problems = evidence_errors(finding, sections, required, target)
    if not isinstance(finding.get("type"), str) or finding["type"] not in expected_types(target, expected):
        problems.append(f"неподходящий type={finding.get('type')!r}")
    verdict = finding.get("verdict")
    if expected == "stale_reference":
        if verdict not in {"conflict", "needs_expert"}:
            problems.append("отмена редакции не выявлена")
    elif expected in {"modality_control", "terminology_control"}:
        if verdict != "compatible":
            problems.append(f"совместимость не установлена: {verdict}")
    elif verdict != expected:
        problems.append(f"ожидался {expected}, получен {verdict}")
    if expected == "needs_expert":
        if finding.get("recommended_months") is not None:
            problems.append("при отсутствующем R93 предложен срок")
        if "R93" not in str(finding.get("reason", "")):
            problems.append("объяснение не называет отсутствующий R93")
    if target.endswith("/2.1"):
        for item in finding.get("evidence") or []:
            if isinstance(item, dict) and item.get("doc_id") == "P26" and item.get("version") != version:
                problems.append("решение об интервале ссылается на недействующую редакцию P26")
        if expected == "conflict" and finding.get("recommended_months") is not None:
            bound = 6 if target == "I31/2.1" else 9
            proposed = finding["recommended_months"]
            if type(proposed) is not int or not 0 < proposed <= bound:
                problems.append(f"предлагаемый срок {proposed!r} нарушает предел {bound} месяцев")
    return problems


def check_snapshot(report, phase, payload, rows, sections):
    if payload is None:
        report.record("BLOCKED", phase, "CLI не вернул findings")
        return
    grouped = defaultdict(list)
    for finding in payload["findings"]:
        grouped[case_address(finding)].append(finding)
    problems = []
    for target, cards in grouped.items():
        if len(cards) != 1 or target not in TARGET_FACT:
            problems.append(f"{target!r}: {len(cards)} карточек")
        for card in cards:
            _, errors = validated_quotes(card, sections)
            problems.extend(f"{target}: {message}" for message in errors)
            for name, allowed in (("type", TYPES), ("severity", SEVERITIES), ("confidence", CONFIDENCES)):
                if not isinstance(card.get(name), str) or card[name] not in allowed:
                    problems.append(f"{target}: {name}={card.get(name)!r}")
    report.check(f"{phase} / адреса и поля карточек", problems or ([] if grouped else ["нет карточек"]))
    date = (payload.get("context") or {}).get("analysis_date")
    report.check(f"{phase} / дата", [] if date == DATES[phase] else [f"получена {date!r}"])
    coverage = (payload.get("coverage") or {}).get("unprocessed", [])
    for row in rows:
        if row["date"] not in {"both", phase}:
            continue
        target = row["target"]
        label = f"{phase} / {target} / {row['verdict']}"
        cards = grouped[target]
        doc, section = target.split("/")
        marked = [item for item in coverage if isinstance(item, dict)
                  and item.get("doc_id") == doc and item.get("section_id") == section
                  and item.get("reason")]
        control = row["verdict"] in {"modality_control", "terminology_control"} or target.endswith("/2.5")
        undecided = not cards or all(card.get("verdict") == "needs_expert" for card in cards)
        if marked and control and undecided:
            report.record("BLOCKED", label, str(marked[0]["reason"]))
            continue
        if not cards:
            report.record("FAIL", label, "нет находки" + ("; есть предупреждение" if marked else ""))
            continue
        report.check(label, check_row(cards[0], row, phase, sections))


def encoded(item):
    return json.dumps(item, sort_keys=True, ensure_ascii=False)


def canonical_cards(items):
    normalized = []
    for item in items:
        card = dict(item)
        if isinstance(card.get("evidence"), list):
            card["evidence"] = sorted(card["evidence"], key=encoded)
        normalized.append(encoded(card))
    return sorted(normalized)


def check_transition(report, moves, same, snapshots):
    for index, result in enumerate(moves + [same]):
        label = ("переход", "повтор перехода", "повтор снимка")[index]
        if result is None:
            report.record("BLOCKED", label, "нет результата revisions")
            continue
        problems = []
        if result.get("equivalent") is not True:
            problems.append("не подтверждена эквивалентность полному прогону")
        after = snapshots["after"]
        if after is not None and canonical_cards(result["findings"]) != canonical_cards(after["findings"]):
            problems.append("findings расходятся с независимым analyze")
        alerts = result.get("alerts")
        if not isinstance(alerts, list) or not all(isinstance(item, dict) for item in alerts):
            report.record("FAIL", label, "нужен массив alerts")
            continue
        expected = CHANGED if index < 2 else set()
        observed = [case_address(item) for item in alerts]
        if Counter(observed) != Counter(expected):
            problems.append(f"алерты {observed!r}, ожидались {sorted(expected)!r}")
        for item in alerts:
            if not isinstance(item.get("reason"), str) or not item["reason"].strip():
                problems.append(f"{case_address(item)}: нет причины пересмотра")
            for phase in ("before", "after"):
                snapshot = item.get(phase)
                if not isinstance(snapshot, dict) or case_address(snapshot) != case_address(item):
                    problems.append(f"{case_address(item)}: некорректный {phase}")
                    continue
                observation = snapshots[phase]
                if observation is not None:
                    corresponding = [card for card in observation["findings"]
                                     if case_address(card) == case_address(item)]
                    if canonical_cards([snapshot]) != canonical_cards(corresponding):
                        problems.append(f"{case_address(item)}: {phase} расходится с analyze")
        report.check(label, problems)
    first, second = moves
    if all(isinstance(item, dict) and isinstance(item.get("alerts"), list) for item in moves):
        repeated = sorted(map(encoded, first["alerts"])) == sorted(map(encoded, second["alerts"]))
        report.check("повторяемость содержимого алертов", [] if repeated else ["различия"])


def main():
    report = Report()
    sections = sources()
    with (HERE / "expectations.tsv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    call_cli(report, "analyze каталог", "analyze", DOCUMENTS)
    snapshots = {}
    for phase, date in DATES.items():
        snapshots[phase] = call_cli(report, f"analyze {date}", "analyze", DOCUMENTS, "--analysis-date", date)
        check_snapshot(report, phase, snapshots[phase], rows, sections)
    results = []
    for old in ("before", "before", "after"):
        results.append(call_cli(report, f"revisions {old} → after", "revisions", DOCUMENTS, DOCUMENTS,
                                "--old-date", DATES[old], "--new-date", DATES["after"], "--verify-full"))
    check_transition(report, results[:2], results[2], snapshots)
    print(" ".join(f"{key}={report.counts[key]}" for key in ("PASS", "FAIL", "BLOCKED")))
    return 1 if report.counts["FAIL"] else 2 if report.counts["BLOCKED"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
