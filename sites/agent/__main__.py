import argparse
import json
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .adapters import GrammarExtractor, LocalSnapshot, ScopeSearch, read_knowledge
from .document_input import document_record
from .editions import select_editions
from .usecases import Analyzer, Run, alerts, revise


def snapshot(path: Path, analysis_date: str | None = None) -> LocalSnapshot:
    if path.is_file() and path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and analysis_date is not None:
            data["analysis_date"] = analysis_date
        return LocalSnapshot(data)
    directory = path.is_dir()
    if directory:
        files = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in {".txt", ".docx", ".pdf"})
        if not files:
            raise ValueError(f"{path}: в каталоге отсутствуют файлы TXT, DOCX и PDF.")
    else:
        files = [path]
    day = date.fromisoformat(analysis_date) if analysis_date is not None else date.today()
    effective_date = day.isoformat()
    records = []
    warnings = []
    for file in files:
        try:
            record, file_warnings = document_record(file)
        except (ValueError, OSError) as error:
            if not directory:
                raise
            warnings.append(f"Пропущен файл {file.name}. {error}")
            continue
        records.append(record)
        warnings.extend(file_warnings)
    rows, selection_warnings = select_editions(records, effective_date)
    return LocalSnapshot({"analysis_date": effective_date, "sections": rows}, natural=True,
                         warnings=warnings + list(selection_warnings))


def coverage(run: Run) -> dict:
    unprocessed = []
    for address, claim in sorted(run.claims.items()):
        if claim.kind == "unknown":
            reason = "Не распознаны роль пункта или применимое требование."
        elif claim.parameter == "unknown" or (claim.kind == "instruction" and claim.months is None and not claim.amount):
            reason = "Не удалось извлечь однозначное требование из текста инструкции."
        elif claim.kind == "instruction" and not claim.object_id:
            reason = "Не определён объект требования."
        else:
            continue
        entry = run.entries[address]
        unprocessed.append(dict(doc_id=address.doc_id, section_id=address.section_id,
                                version=entry.version, source_file=entry.source_file, reason=reason))
    empty_reason = None
    if not run.cases:
        empty_reason = ("На дату анализа нет доступных пунктов." if not run.entries else
                        "Не распознано ни одной проверяемой инструкции. Пустой список не подтверждает согласованность документов.")
    physical = {(a.doc_id, a.section_id) for a in run.entries}
    return dict(total_sections=len(physical), unprocessed=unprocessed, empty_reason=empty_reason)


def transcript(run: Run, source: LocalSnapshot) -> dict:
    analysis_date, fingerprint, catalog, extractor, policy = run.context_key
    return {
        "findings": [asdict(f) for f in run.findings()],
        "dependencies": {case.finding.case_id: sorted(case.watched_docs) for case in run.results()},
        "trace": [asdict(read) for read in run.trace],
        "coverage": coverage(run),
        "warnings": list(source.warnings),
        "documents": list(source.documents.values()),
        "work": asdict(run.work),
        "context": {
            "analysis_date": analysis_date, "knowledge_sha256": fingerprint,
            "catalog_version": catalog, "extractor_version": extractor, "policy_version": policy,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Офлайн-сверка требований из файла или каталога TXT, DOCX, PDF либо снимка JSON.")
    routes = parser.add_subparsers(dest="command", required=True)
    for name, description in (
        ("analyze", "Проверить все инструкции в снимке."),
        ("why", "Показать основание и роли дословных цитат одной находки."),
        ("missing", "Показать недостающие основания для инструкции."),
    ):
        route = routes.add_parser(name, help=description)
        route.add_argument("input", type=Path)
        route.add_argument("--analysis-date", metavar="YYYY-MM-DD")
        if name != "analyze":
            route.add_argument("case_id")
    corpus = routes.add_parser("corpus-search", help="Найти и прочитать фрагменты опубликованного корпуса через MCP.")
    corpus.add_argument("query")
    corpus.add_argument("--limit", type=int, default=5)
    corpus.add_argument("--original", action="store_true", help="Прочитать найденные места из оригиналов S3.")
    routes.add_parser("corpus-analyze", help="Запустить анализатор на опубликованном снимке через MCP.")
    revisions = routes.add_parser("revisions", help="Сравнить выборочный пересчёт с полным.")
    revisions.add_argument("old", type=Path)
    revisions.add_argument("new", type=Path)
    revisions.add_argument("--verify-full", action="store_true", help="Также выполнить эталонный полный прогон.")
    revisions.add_argument("--analysis-date", metavar="YYYY-MM-DD", help="Дата по умолчанию для обоих снимков.")
    revisions.add_argument("--old-date", metavar="YYYY-MM-DD", help="Дата первого снимка.")
    revisions.add_argument("--new-date", metavar="YYYY-MM-DD", help="Дата второго снимка.")
    args = parser.parse_args()
    try:
        docs = Path(__file__).resolve().parents[1] / "docs" / "agent"
        analyzer = Analyzer(read_knowledge(docs), GrammarExtractor(), ScopeSearch)
        if args.command in {"corpus-search", "corpus-analyze"}:
            from .mcp_corpus import CorpusClient, CorpusSnapshot
            with CorpusClient() as client:
                source = CorpusSnapshot(client)
                if args.command == "corpus-search":
                    hits = client.call("search_fragments", snapshot=source.snapshot, query=args.query, limit=args.limit)["hits"]
                    output = {"snapshot": source.snapshot, "hits": [
                        source.original(hit["id"]) if args.original else
                        client.call("read_fragment", snapshot=source.snapshot, fragment=hit["id"]) for hit in hits]}
                else:
                    analyzer = Analyzer(read_knowledge(docs), GrammarExtractor(), source.candidates)
                    output = transcript(analyzer.analyze(source), source)
                    originals = {}
                    for finding in output["findings"]:
                        for evidence in finding["evidence"]:
                            fragment = evidence["section_id"]
                            evidence["source"] = source.locate(fragment)
                            if finding["verdict"] == "needs_expert":
                                try:
                                    if fragment not in originals:
                                        originals[fragment] = source.original(fragment)
                                    evidence["original"] = originals[fragment]
                                except ValueError as error:
                                    output["warnings"].append(f"Не удалось прочитать оригинал {fragment}: {error}")
                    output["snapshot"] = source.snapshot
                print(json.dumps(output, ensure_ascii=False, indent=2))
                return 0
        if args.command == "revisions":
            old = snapshot(args.old, args.old_date or args.analysis_date)
            new = snapshot(args.new, args.new_date or args.analysis_date)
            if args.verify_full:
                result = revise(analyzer, old, new)
                output = transcript(result.incremental, new)
                output.update(equivalent=result.equivalent, full_work=asdict(result.reference.work))
                changes = result.notifications
                status = 0 if result.equivalent else 1
            else:
                previous = analyzer.analyze(old)
                current = analyzer.analyze(new, previous)
                output = transcript(current, new)
                changes = alerts(previous, current)
                status = 0
            output["old_warnings"] = list(old.warnings)
            output["alerts"] = [asdict(alert) for alert in changes]
        else:
            source = snapshot(args.input, args.analysis_date)
            run = analyzer.analyze(source)
            output = transcript(run, source)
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
