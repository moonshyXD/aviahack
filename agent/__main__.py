import argparse
import json
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .adapters import LocalSnapshot, ScopeSearch, read_knowledge
from .model_extraction import annotate_extraction, configured_extractor
from .document_input import document_record
from .constraints import Limit
from .domain import AD_ACTION_DEADLINE
from .easa import PARAMETER as AMP_DEADLINE
from .easa_coverage import describe_clause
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
        files = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in {".txt", ".md", ".docx", ".pdf"})
        if not files:
            raise ValueError(f"{path}: в каталоге отсутствуют файлы TXT, Markdown (.md), DOCX и PDF.")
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
    return snapshot_records(records, warnings, effective_date)


def snapshot_records(records, warnings, effective_date):
    archive = {}
    rows, selection_warnings = select_editions(records, effective_date, archive=archive)
    return LocalSnapshot({"analysis_date": effective_date, "sections": rows}, natural=True,
                         warnings=warnings + list(selection_warnings), archive=archive)


def coverage(run: Run) -> dict:
    unprocessed = []
    recognized = []
    context_pages = []
    for address, claim in sorted(run.claims.items()):
        entry = run.entries[address]
        if not run.cases and claim.kind in {"general", "exception"} and (claim.amount or claim.months is not None):
            if claim.parameter == AMP_DEADLINE:
                description = f"Пересмотр программы технического обслуживания (AMP) — {Limit.of(claim).label} со дня вступления директивы в силу."
            elif claim.parameter.startswith(AD_ACTION_DEADLINE):
                description = (f"Действие «{claim.parameter.removeprefix(AD_ACTION_DEADLINE)}» — "
                               f"{Limit.of(claim).label} со дня вступления директивы в силу.")
            else:
                description = "Требование из документа"
            recognized.append(dict(doc_id=address.doc_id, section_id=address.section_id, version=entry.source_version or entry.version,
                                   source_file=entry.source_file, scope_quote=entry.scope_quote, quote=claim.quote,
                                   description=description, condition=claim.condition))
        if claim.kind in {"unknown", "instruction"} and not claim.object_id and (claim.amount or claim.months is not None):
            reason = "Значение извлечено, но объект требования не определён."
        elif claim.kind == "unknown":
            reason = "Не распознаны роль пункта или применимое требование."
        elif claim.parameter == "unknown" or (claim.kind == "instruction" and claim.months is None and not claim.amount):
            reason = "Не удалось извлечь однозначное требование из текста инструкции."
        elif claim.kind == "instruction" and not claim.object_id:
            reason = "Не определён объект требования."
        else:
            continue
        row = dict(doc_id=address.doc_id, section_id=address.section_id, version=entry.version,
                   source_file=entry.source_file, reason=reason)
        if entry.physical_page:
            row["page"] = entry.physical_page
        if entry.read_issue:
            row["reason"] = entry.read_issue
        elif address.doc_id.startswith("EASA AD "):
            if address.section_id.startswith("page-"):
                row["reason"] = "Текст страницы сохранён для проверки контекста."
                context_pages.append(row)
                continue
            if address.section_id != "unverified-document":
                row["reason"], row["quote"] = describe_clause(run.source_texts[address])
                if claim.review_quotes:
                    row["model_quotes"] = list(claim.review_quotes)
        unprocessed.append(row)
    empty_reason = None
    if not run.cases:
        empty_reason = ("На дату анализа нет доступных пунктов." if not run.entries else
                        "Нет проверяемых инструкций или сопоставимых норм из разных документов. Пустой список не подтверждает согласованность документов.")
        documents = {a.doc_id for a in run.entries}
        if recognized and len(documents) == 1:
            empty_reason = (f"На {run.context_key[0]} для проверки выбран один документ — {next(iter(documents))}. "
                            "Чтобы получить карточку сравнения, добавьте инструкцию или второй документ "
                            "с требованием к тому же объекту и операции.")
    physical = {(a.doc_id, a.section_id) for a in run.entries}
    return dict(total_sections=len(physical), unprocessed=unprocessed, context_pages=context_pages, empty_reason=empty_reason, recognized=recognized)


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
    parser = argparse.ArgumentParser(description="Офлайн-сверка требований из файла или каталога TXT, Markdown (.md), DOCX, PDF либо снимка JSON.")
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
        extractor = configured_extractor()
        analyzer = Analyzer(read_knowledge(docs), extractor, ScopeSearch)
        if args.command == "revisions":
            old = snapshot(args.old, args.old_date or args.analysis_date)
            new = snapshot(args.new, args.new_date or args.analysis_date)
            if args.verify_full:
                result = revise(analyzer, old, new)
                run = result.incremental
                output = transcript(run, new)
                output.update(equivalent=result.equivalent, full_work=asdict(result.reference.work))
                changes = result.notifications
                status = 0 if result.equivalent else 1
            else:
                previous = analyzer.analyze(old)
                run = analyzer.analyze(new, previous)
                output = transcript(run, new)
                changes = alerts(previous, run)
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
        annotate_extraction(extractor, output, run)
    except (OSError, ValueError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
