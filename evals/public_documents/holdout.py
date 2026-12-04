"""Контрфактическая проверка на временной копии пяти QA-документов."""

import tempfile
from pathlib import Path

from check import DOCUMENTS, Report, call_cli, case_address


SUBSTITUTIONS = {
    "reglament.txt": ("Масса заполненной кассеты не должна превышать 2,5 кг.",
                      "Минимальная масса заполненной кассеты составляет 1,75 кг."),
    "instruktsiya_sklad.txt": ("масса заполненной кассеты в исполнении А составляет 2500 г.",
                               "масса заполненной кассеты в исполнении А составляет 1749 г."),
    "instruktsiya_tsekh.txt": ("масса заполненной кассеты в исполнении Б составляет 2600 г.",
                               "масса заполненной кассеты в исполнении Б составляет 1750 г."),
}
EXPECTED = {"I31/2.2": "conflict", "I82/2.2": "compatible"}


def render(folder):
    for path in DOCUMENTS.glob("*.txt"):
        contents = path.read_text(encoding="utf-8")
        if path.name in SUBSTITUTIONS:
            original, replacement = SUBSTITUTIONS[path.name]
            if contents.count(original) != 1:
                raise ValueError(f"{path.name}: отсутствует уникальный исходный фрагмент")
            contents = contents.replace(original, replacement)
        (folder / path.name).write_text(contents, encoding="utf-8")


def main():
    report = Report()
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        render(folder)
        result = call_cli(report, "holdout / analyze", "analyze", folder, "--analysis-date", "2026-04-01")
        if result is None:
            return 1
        for target, expected in EXPECTED.items():
            cards = [card for card in result["findings"] if case_address(card) == target]
            problems = []
            if len(cards) != 1 or cards[0].get("verdict") != expected:
                problems.append(f"ожидался {expected}, получено {[card.get('verdict') for card in cards]}")
            doc = target.split("/")[0]
            target_file = "instruktsiya_sklad.txt" if doc == "I31" else "instruktsiya_tsekh.txt"
            observed_mass = "1749 г" if doc == "I31" else "1750 г"
            for source, point, filename, facts in [
                (doc, "2.2", target_file, (observed_mass,)),
                ("R47", "1.2", "reglament.txt", ("Минимальная масса", "1,75 кг")),
            ]:
                actual = [entry for card in cards for entry in card.get("evidence", [])
                          if (entry.get("doc_id"), entry.get("version"), entry.get("section_id"))
                          == (source, "1", point) and Path(str(entry.get("source_file"))).name == filename]
                text = (folder / filename).read_text(encoding="utf-8")
                paragraph = next(line for line in text.splitlines() if line.startswith(f"{point}. "))
                quotes = [entry["quote"] for entry in actual if isinstance(entry.get("quote"), str)
                          and entry["quote"] in paragraph]
                if not all(any(fact in quote for quote in quotes) for fact in facts):
                    problems.append(f"{source}/1/{point}: нет решающей дословной цитаты")
            report.check(f"holdout / {target}", problems)
    return int(bool(report.counts["FAIL"]))


if __name__ == "__main__":
    raise SystemExit(main())
