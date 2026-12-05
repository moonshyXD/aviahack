"""Integration check. DATABASE_URL and ELASTICSEARCH_URL must point to a dedicated test stack."""
import os
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from service.agent_cli import LocalAgent
from agent.domain import Address, Claim
from agent.ports import Entry
from service.domain import Source, Submission, Unavailable, IndexUnavailable, cards
from service.elastic import Elasticsearch
from service.hybrid import RunSearch
from service.repository import Postgres
from service.usecases import Demo


def source(name, text):
    return Source(name, text.encode())


def verify_branch_failure(index, run_id, filename):
    a = Address("I5", "1")
    claim = Claim("instruction", object_id="Вал", quote="Интервал контроля")
    snapshot = SimpleNamespace(manifest=lambda: (Entry(a, "1", "fixture", source_file=filename),))
    info = dict(index_id=str(run_id), collections=["upload", "corpus"], queries=[], warnings=[], indexed=True, dense_model="bge-m3")
    search = RunSearch(snapshot, index, info, {a: claim})
    hits = index.hits
    def interrupt(index_id, body):
        knn = body.get("knn")
        if knn and {"term": {"collection": "corpus"}} in knn["filter"]["bool"]["filter"]:
            raise IndexUnavailable("Отказ тестовой векторной ветки")
        return hits(index_id, body)
    with patch.object(index, "hits", side_effect=interrupt):
        search.search(claim)
    branches = info["queries"][0]["branches"]
    assert branches["upload.bge-m3"] and branches["corpus.bm25"] and branches["corpus.bge-m3"].get("error")
    assert any("corpus.bge-m3" in message for message in info["warnings"])


def main():
    class Corpus:
        version = "edition-1"

        def publication(self):
            return self.version

        def originals(self, publication):
            if self.version == "offline":
                raise Unavailable("Корпус недоступен.")
            assert publication == "edition-1"
            return (source("нормы.txt", "Регламент R2\nВерсия: 1\n1. Объект Вал. Интервал контроля: 18 месяцев."),
                    source("лишняя.txt", "Инструкция I9\nВерсия: 1\n1. Объект Печь. Интервал контроля: 5 месяцев."))

    registry = Postgres(os.environ["DATABASE_URL"])
    registry.initialize()
    corpus = Corpus()
    index = Elasticsearch(os.environ["ELASTICSEARCH_URL"])
    demo = Demo(registry, LocalAgent(Path(__file__).resolve().parents[2]), index, corpus)
    upload = source("нормы.txt", "Регламент R1\nВерсия: 1\n1. Объект Болт. Интервал контроля: 6 месяцев.")
    instruction = source("проверки.txt", "Инструкция I5\nВерсия: 1\n1. Объект Вал. Интервал контроля: 12 месяцев. Основание: регламент R2.\n2. Объект Болт. Интервал контроля: 4 месяца. Основание: регламент R1.")
    standalone = Submission(uuid4(), date(2026, 12, 5), (upload, instruction))
    with patch.object(corpus, "publication", side_effect=AssertionError("unexpected external corpus")):
        isolated, created = demo.submit(standalone)
        assert created and isolated["index_status"] == "ready"
        replay, created = demo.submit(standalone)
        assert not created and replay["run_id"] == isolated["run_id"]
    local_report = registry.run(isolated["run_id"])["report"]
    local_search = local_report["retrieval"]
    assert "comparison" not in local_report and local_search["collections"] == ["upload"]
    assert local_search["dense_model"] == "bge-m3" and not local_search["warnings"]
    branches = [query["branches"] for query in local_search["queries"]]
    assert branches and all(set(branch) == {"upload.bm25", "upload.bge-m3"} for branch in branches)
    assert any(all(any(hit[0] == "R1" for hit in hits) for hits in branch.values()) for branch in branches)
    from service.tests.shared_indices import verify_generation_recovery, verify_shared_indices
    verify_shared_indices(demo, standalone)
    verify_generation_recovery(demo)
    print("PASS: independent processes share one build; preview, lost acknowledgements, fencing, legacy and repair.")
    job = Submission(uuid4(), date(2026, 12, 5), (upload, instruction), name="Сверка", include_corpus=True)
    ref, created = demo.submit(job)
    assert created and ref["index_status"] == "ready"
    run_id = ref["run_id"]
    saved = demo.report(run_id)
    report = saved["report"]
    info = report["comparison"]
    retrieval = report["retrieval"]
    assert retrieval["indexed"] and retrieval["dense_model"] == "bge-m3" and not retrieval["warnings"], retrieval["warnings"]
    branches = [query["branches"] for query in retrieval["queries"]]
    assert any(q.get("corpus.bge-m3") and q.get("upload.bm25") for q in branches)
    verify_branch_failure(index, retrieval["index_id"], instruction.name)
    assert len(report["findings"]) == 2 and all(f["verdict"] == "conflict" for f in report["findings"]), report["findings"]
    external = next(row for row in info["corpus_files"] if row["name"] == upload.name)
    assert external["key"] != upload.name
    assert demo.original(run_id, external["key"]).digest == external["sha256"]
    assert demo.original(run_id, upload.name).data == upload.data
    from fastapi.encoders import jsonable_encoder
    from service.reports import render_report
    baseline_exports = {fmt: render_report(jsonable_encoder(saved), fmt) for fmt in ("json", "html")}
    corpus.version = "edition-2"
    corpus.version = "edition-3"
    assert demo.submit(job)[0]["run_id"] == run_id and demo.report(run_id) == saved
    assert all(render_report(jsonable_encoder(demo.report(run_id)), fmt) == content for fmt, content in baseline_exports.items())
    assert render_report(jsonable_encoder(saved), "docx").startswith(b"PK")
    demo = Demo(registry, LocalAgent(Path(__file__).resolve().parents[2]), index, corpus)
    changed = Submission(uuid4(), job.analysis_date, (source(instruction.name, instruction.data.decode().replace("12 месяцев", "18 месяцев")),),
                         set_id=ref["set_id"], base_run_id=run_id, replace_name=instruction.name)
    assert demo.preview(changed)["cards"]
    revision = demo.submit(changed)[0]["run_id"]
    updated = demo.report(revision)["report"]
    assert updated["comparison"]["publication"] == "edition-1" and updated["alerts"]
    assert updated["work"]["previous_run_reused"]
    corpus.version = "offline"
    with patch("service.hybrid.encoder", side_effect=RuntimeError("test offline encoder")):
        partial = demo.submit(Submission(uuid4(), job.analysis_date, (instruction, upload), name="Частичная", include_corpus=True))[0]
    limited = demo.report(partial["run_id"])["report"]
    assert limited["comparison"]["status"] == "partial" and not limited["retrieval"]["dense_model"]
    assert any("BGE-M3" in w for w in limited["warnings"])
    partial_revision = Submission(uuid4(), job.analysis_date, (upload,), set_id=partial["set_id"],
                                  base_run_id=partial["run_id"], replace_name=upload.name)
    corpus.version = "edition-2"
    demo.preview(partial_revision)
    corpus.version = "edition-3"
    pinned = demo.submit(partial_revision)[0]
    assert demo.report(pinned["run_id"])["report"]["comparison"] == limited["comparison"]

    def norm(code, obj, months):
        return source(code + ".txt", f"Регламент {code}\nВерсия: 1\n1. Объект {obj}. Интервал контроля: {months} месяцев.")

    corpus.version = "edition-1"
    with patch.object(corpus, "originals", return_value=(norm("R90", "Вал", 10), norm("R91", "Вал", 12))):
        norms = demo.submit(Submission(uuid4(), job.analysis_date, (norm("R92", "Вал", 14),),
                                       name="Нормы", include_corpus=True))[0]
    scoped = demo.report(norms["run_id"])["report"]
    finding, = scoped["findings"]
    assert {e["doc_id"] for e in finding["evidence"]} == {"R90", "R91", "R92"}
    assert scoped["retrieval"]["queries"][0]["branches"]["corpus.bge-m3"]
    replacement = Submission(uuid4(), job.analysis_date, (norm("R92", "Болт", 14),),
                             set_id=norms["set_id"], base_run_id=norms["run_id"], replace_name="R92.txt")
    preview = demo.preview(replacement)["cards"]
    revised_norms = demo.submit(replacement)[0]
    only_removed, = cards(registry.run(revised_norms["run_id"]))
    assert only_removed["after"] is None and only_removed["before"]["case_id"] == finding["case_id"]
    assert preview[0]["after"] is None and preview[0]["reason"] == only_removed["reason"]
    print("PASS: both scopes, separate BM25/BGE-M3 failure, saved SHA and replay, cold revision, pinned partial preview, three standalone norms and removal from the set.")


if __name__ == "__main__":
    main()
