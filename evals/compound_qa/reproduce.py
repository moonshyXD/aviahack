"""Reproduce the two snapshots and independent transformations with an unchanged build."""

import argparse
import hashlib

import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = "2026-06-30"
NEW = "2026-07-01"
DURATIONS = {
    "не более 3 месяцев": "не более трёх месяцев",
    "не более 4 месяцев": "не более четырёх месяцев",
    "не более 6 месяцев": "не более шести месяцев",
    "3 месяца": "три месяца",
    "4 месяца": "четыре месяца",
    "5 месяцев": "пять месяцев",
    "6 месяцев": "шесть месяцев",
    "7 месяцев": "семь месяцев",
    "8 месяцев": "восемь месяцев",
    "9 месяцев": "девять месяцев",
}

def transform(text, mode):
    if mode == "words":
        for key, value in DURATIONS.items():
            text = text.replace(key, value)
        return text
    if mode != "reordered":
        return text
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith(("1.1. ", "2.1. ")):
            sid, body = line.rstrip().split(". ", 1)
            obj, first, second = body[:-1].split(". ")
            lines[i] = f"{sid}. {obj}. {second}. {first}.\n"
        elif line.startswith(("1.2. ", "1.3. ")):
            pattern = r"Для исполнения ([АБ]) действуют оба требования\. (.*)\."
            lines[i] = re.sub(pattern, r"\2. Оба требования действуют для исполнения \1.", line)
    return "".join(lines)

def run(build, dest, module, *args):
    with dest.open("xb") as sink:
        subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                       cwd=build, stdout=sink, check=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("output", type=Path, help="New or empty destination")
    args = parser.parse_args()
    build = args.build.resolve()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("output must be empty")
    for line in (HERE / "SHA256SUMS").read_text().splitlines():
        checksum, name = line.split(maxsplit=1)
        if hashlib.sha256((HERE / name).read_bytes()).hexdigest() != checksum:
            raise ValueError(f"Sealed input changed: {name}")
    docs = HERE / "documents"
    run(build, out / "first.json", "agent", "analyze", docs, "--analysis-date", OLD)
    run(build, out / "repeat.json", "agent", "analyze", docs, "--analysis-date", OLD)
    run(build, out / "new.json", "agent", "analyze", docs, "--analysis-date", NEW)
    run(build, out / "revision.json", "agent", "revisions", docs, docs, "--old-date", OLD,
        "--new-date", NEW, "--verify-full")
    with tempfile.TemporaryDirectory() as temp:
        cache = Path(temp)
        for mode in ("file_order", "reordered", "words"):
            folder = cache / mode
            folder.mkdir()
            for rank, source in enumerate(sorted(docs.glob("*.txt"), reverse=True)):
                name = f"{rank}-{source.name}" if mode == "file_order" else source.name
                (folder / name).write_text(transform(source.read_text(), mode))
            for date, label in ((OLD, "old"), (NEW, "new")):
                run(build, out / f"{mode}-{label}.json", "agent", "analyze", folder,
                    "--analysis-date", date)
        last = cache / "old.json"
        current = cache / "new.json"
        run(build, out / "worker-old.json", "service.analyze_worker", docs, OLD, last)
        run(build, out / "worker-new.json", "service.analyze_worker", docs, NEW, current, docs, OLD, last)
        run(build, out / "worker-replay.json", "service.analyze_worker", docs, NEW,
            cache / "replay.json", docs, NEW, current)

if __name__ == "__main__":
    main()
