import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .adapters import GrammarExtractor, LocalSnapshot, ScopeSearch, read_knowledge
from .usecases import Analyzer, Run, alerts, revise


def snapshot(path: Path) -> LocalSnapshot:
    return LocalSnapshot(json.loads(path.read_text(encoding="utf-8")))


def transcript(run: Run) -> dict:
    analysis_date, fingerprint, catalog, extractor, policy = run.context_key
    return {
        "findings": [asdict(f) for f in run.findings()],
        "trace": [asdict(read) for read in run.trace],
        "work": asdict(run.work),
        "context": {
            "analysis_date": analysis_date, "knowledge_sha256": fingerprint,
            "catalog_version": catalog, "extractor_version": extractor, "policy_version": policy,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Сверка точных календарных сроков в учебном снимке.")
    routes = parser.add_subparsers(dest="command", required=True)
    for name, description in (
        ("analyze", "Проверить все инструкции в снимке."),
        ("why", "Показать основание и роли дословных цитат одной находки."),
        ("missing", "Показать недостающие основания для инструкции."),
    ):
        route = routes.add_parser(name, help=description)
        route.add_argument("input", type=Path)
        if name != "analyze":
            route.add_argument("case_id")
    revisions = routes.add_parser("revisions", help="Сравнить выборочный пересчёт с полным.")
    revisions.add_argument("old", type=Path)
    revisions.add_argument("new", type=Path)
    revisions.add_argument("--verify-full", action="store_true", help="Также выполнить эталонный полный прогон.")
    args = parser.parse_args()
    try:
        docs = Path(__file__).resolve().parents[1] / "docs" / "agent"
        analyzer = Analyzer(read_knowledge(docs), GrammarExtractor(), ScopeSearch)
        if args.command == "revisions":
            old, new = snapshot(args.old), snapshot(args.new)
            if args.verify_full:
                result = revise(analyzer, old, new)
                output = transcript(result.incremental)
                output.update(equivalent=result.equivalent, full_work=asdict(result.reference.work))
                changes = result.notifications
                status = 0 if result.equivalent else 1
            else:
                previous = analyzer.analyze(old)
                current = analyzer.analyze(new, previous)
                output = transcript(current)
                changes = alerts(previous, current)
                status = 0
            output["alerts"] = [asdict(alert) for alert in changes]
        else:
            run = analyzer.analyze(snapshot(args.input))
            output = transcript(run)
            if args.command in {"why", "missing"}:
                case = next((f for f in run.findings() if f.case_id == args.case_id), None)
                if case is None:
                    raise ValueError(f"Инструкция {args.case_id} отсутствует в снимке.")
                output["findings"] = [asdict(case)]
                if args.command == "missing":
                    output["missing"] = case.reason if case.verdict == "needs_expert" else None
            status = 0
    except (OSError, ValueError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
