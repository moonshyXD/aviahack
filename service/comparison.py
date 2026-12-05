"""Pin corpus originals to a run and keep their identities separate from upload names."""
from dataclasses import replace
from pathlib import PurePath
from agent.domain import align_cases

from .domain import Unavailable


def pinned_corpus(corpus, prior, previous):
    if prior:
        saved = {source.name: source for source in previous}
        sources = tuple(replace(saved[row["key"]], name=row["name"], corpus_title=row.get("title"),
                                source_url=row.get("source_url"), observed_at=row.get("observed_at"), storage_key=row.get("storage_key")) for row in prior["corpus_files"])
        return prior["publication"], sources, prior.get("error")
    publication = None
    try:
        if corpus is None:
            raise Unavailable("Подключение к корпусу sites не настроено.")
        publication = corpus.publication()
        return publication, corpus.originals(publication), None
    except Unavailable as error:
        return publication, (), str(error)


def combined_files(uploads, publication, originals, error):
    by_name = {source.name: source for source in uploads}
    by_digest = {source.digest: source.name for source in uploads}
    corpus_files = []
    for source in originals:
        key = by_digest.get(source.digest)
        if key is None:
            key = source.name
            if key in by_name:
                suffix = PurePath(key).suffix
                key = "sites-" + source.digest + suffix
                while key in by_name:
                    key = "_" + key
            by_name[key] = replace(source, name=key)
            by_digest[source.digest] = key
        corpus_files.append(dict(key=key, name=source.name, sha256=source.digest,
                                 title=source.corpus_title, source_url=source.source_url,
                                 observed_at=source.observed_at, storage_key=source.storage_key))
    info = dict(publication=publication, status="partial" if error else "ready",
                uploads=[s.name for s in uploads], corpus_files=corpus_files, error=error)
    return tuple(by_name.values()), info


def scope_report(report, comparison, previous_report):
    uploads = set(comparison["uploads"])
    def touches(finding):
        return any(e["source_file"] in uploads for e in finding["evidence"])
    report["findings"] = [f for f in report["findings"] if touches(f)]
    ids = {f["case_id"] for f in report["findings"]}
    if "alerts" in report:
        old = {f["case_id"]: f for f in previous_report.get("findings", ())}
        new = {f["case_id"]: f for f in report["findings"]}
        pairs = align_cases({k: f.get("requirement_id", "") for k, f in old.items()},
                            {k: f.get("requirement_id", "") for k, f in new.items()})
        events = {a["case_id"]: a for a in report["alerts"]}
        scoped = []
        def address(e):
            return e.get("doc_id"), e.get("section_id"), e.get("fragment", "")
        grouped = {address(e) for f in new.values() for e in f["evidence"] if e.get("role") == "peer_instruction"}
        for key in sorted(old.keys() - set(pairs.values())):
            if any(e.get("role") == "target_instruction" and address(e) in grouped for e in old[key]["evidence"]):
                continue
            reason = "norm_comparison_removed" if old[key]["rule_id"] in {"norm_limits", "norm_priority", "peer_instructions", "peer_bound"} else "instruction_removed"
            scoped.append(dict(case_id=key, before=old[key], after=None, reason=reason))
        for key, finding in new.items():
            before = old.get(pairs.get(key))
            if before is None:
                if finding["verdict"] != "compatible" or (finding.get("expert_review") or {}).get("required"):
                    scoped.append(dict(case_id=key, before=None, after=finding, reason="new_finding"))
            elif key in events:
                scoped.append(dict(events[key], before=before, after=finding))
        report["alerts"] = scoped
    report["dependencies"] = {key: value for key, value in report.get("dependencies", {}).items() if key in ids}
    if not ids and not report.get("coverage", {}).get("empty_reason"):
        report["coverage"]["empty_reason"] = "Для загруженных документов нет подтверждённых сопоставимых требований."
    report["context"]["corpus_publication"] = comparison["publication"]
    report["comparison"] = comparison
    if comparison["error"]:
        report["warnings"].append("Выполнена внутренняя сверка. Корпус не проверен. " + comparison["error"]
                                  + " Для повторной проверки корпуса запустите новую сверку.")
