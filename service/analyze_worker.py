"""Private CLI for reusing a previous, service-owned analysis in an isolated process."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

from agent.__main__ import snapshot, snapshot_records, transcript
from agent.adapters import ScopeSearch, read_knowledge
from agent.model_extraction import annotate_extraction, configured_extractor
from agent.domain import Address, Claim, Evidence, Finding
from agent.ports import Entry
from agent.maintenance import AircraftScope
from agent.review import ExpertReview
from agent.usecases import Analyzer, BasisGap, Checked, Run, alerts


def stored_case(case: Checked):
    return [asdict(case.finding), sorted(case.watched_docs), [asdict(gap) for gap in case.gaps]]


def checked_case(data):
    finding, docs, gaps = data
    finding["evidence"] = tuple(Evidence(**e) for e in finding["evidence"])
    finding["priority_documents"] = tuple(finding.get("priority_documents", ()))
    finding["basis_indices"] = tuple(finding.get("basis_indices", ()))
    finding["comparison_pairs"] = tuple(tuple(pair) for pair in finding.get("comparison_pairs", ()))
    if finding.get("expert_review") is not None:
        finding["expert_review"] = ExpertReview(**finding["expert_review"])
    return Checked(Finding(**finding), frozenset(docs), frozenset(BasisGap(**g) for g in gaps))


def save_run(run: Run, path: Path) -> None:
    rows = []
    for address, entry in run.entries.items():
        case = run.cases.get(address)
        rows.append([asdict(entry), run.source_texts[address], asdict(run.claims[address]), stored_case(case) if case else None])
    data = [run.context_key, rows]
    if run.peer_cases:
        data.append([stored_case(c) for c in run.peer_cases])
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load_run(path: Path) -> Run:
    context, rows, *extra = json.loads(path.read_text(encoding="utf-8"))
    run = Run(tuple(context), {})
    for entry, text, claim, case in rows:
        address = Address(**entry.pop("address"))
        entry["prior_versions"] = tuple(entry["prior_versions"])
        run.entries[address] = Entry(address=address, **entry)
        for field in ("references", "excluded_variants", "items", "exception_references", "context_sections", "review_quotes"):
            claim[field] = tuple(claim.get(field, ()))
        claim["extraction_spans"] = tuple(tuple(pair) for pair in claim.get("extraction_spans", ()))
        if scope := claim.get("aircraft_scope"):
            scope["serial_ranges"] = tuple(tuple(bounds) for bounds in scope["serial_ranges"])
            claim["aircraft_scope"] = AircraftScope(**scope)
        run.claims[address] = Claim(**claim)
        run.source_texts[address] = text
        if case:
            run.cases[address] = checked_case(case)
    if extra:
        run.peer_cases = tuple(checked_case(case) for case in extra[0])
    return run


def analyze(args: list[str]) -> dict:
    current, day, destination, *base = args
    mode = "deepseek"
    if base[:1] == ["--mode"]:
        mode, *base = base[1:]
    extractor = configured_extractor(mode)
    knowledge = read_knowledge(Path("docs/agent"))
    engine = Analyzer(knowledge, extractor, ScopeSearch)
    prepared = None
    if base[:1] == ["--records"]:
        prepared = json.loads(Path(base[1]).read_text(encoding="utf-8"))
        base = base[2:]
    search_config = None
    if base[:1] == ["--search"]:
        search_config = json.loads(Path(base[1]).read_text(encoding="utf-8"))
        base = base[2:]
    old = None
    reused = False
    if base:
        old_input, old_day, cached = base
        if Path(cached).is_file():
            old = load_run(Path(cached))
            reused = True
        else:
            old = engine.analyze(snapshot(Path(old_input), old_day))
            # Archive reconstruction consumes the same provider budget as the current snapshot.
    source = snapshot_records(prepared["records"], prepared["warnings"], day) if prepared else snapshot(Path(current), day)
    previous = old
    norm_files = None
    if search_config:
        from .elastic import Elasticsearch
        from .hybrid import RunSearch
        retrieval = search_config["retrieval"]
        index = Elasticsearch(search_config["endpoint"])
        def candidates(claims):
            return RunSearch(source, index, retrieval, claims)
        engine = Analyzer(knowledge, extractor, candidates)
        norm_files = set(retrieval["uploads"]) or None
        if not reused or "corpus" in retrieval["collections"]:
            previous = None
    run = engine.analyze(source, previous, norm_files=norm_files)
    report = transcript(run, source)
    annotate_extraction(extractor, report, run)
    if search_config:
        report["retrieval"] = retrieval
        report["warnings"].extend(retrieval["warnings"])
    if old is not None:
        report["alerts"] = [asdict(item) for item in alerts(old, run)]
        report["work"]["previous_run_reused"] = reused
    save_run(run, Path(destination))
    return report


if __name__ == "__main__":
    try:
        print(json.dumps(analyze(sys.argv[1:]), ensure_ascii=False))
    except (OSError, ValueError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        sys.exit(2)
