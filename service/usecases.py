from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date
from functools import lru_cache
from typing import Protocol
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from threading import Lock

from .domain import Unavailable, Analysis, Conflict, IndexUnavailable, Missing, Source, Submission, cards, preview_cards
from .search_snapshots import acquire, active_index
from .comparison import combined_files, pinned_corpus, scope_report
from .decisions import Decision, review_case


class Registry(Protocol):
    def decisions(self, run_id: UUID) -> list[dict]: ...
    def record_decision(self, run_id: UUID, command: Decision) -> tuple[dict, bool]: ...
    def operation(self, key: UUID, fingerprint: str) -> dict | None: ...
    def run(self, run_id: UUID) -> dict: ...
    def sources(self, run_id: UUID) -> tuple[Source, ...]: ...
    def snapshot_lock(self, fingerprint: str) -> AbstractContextManager: ...
    def snapshot_generation(self, fingerprint: str) -> UUID | None: ...
    def analysis_state(self, run_id: UUID) -> bytes | None: ...
    def publish(self, job: Submission, set_id: UUID, files: tuple[Source, ...], result: Analysis) -> dict: ...
    def sets(self) -> list[dict]: ...
    def files(self, run_id: UUID) -> list[dict]: ...
    def source(self, run_id: UUID, name: str) -> Source: ...
    def alerts(self) -> list[dict]: ...
    def mark_read(self, alert_id: UUID) -> dict: ...
    def index_job(self, run_id: UUID) -> AbstractContextManager[tuple[list[dict], Callable]]: ...


class Agent(Protocol):
    def excerpt(self, source: Source, page: int | None = None) -> dict: ...
    def version_for(self, mode: str) -> str: ...

    def analyze(self, files: tuple[Source, ...], day: date, previous: tuple[Source, ...],
                old_day: date | None, *, mode="deepseek", search_key=None, index=None, uploads=(),
                prior_state=None, snapshots=None, preview=False, search_scope=None) -> Analysis: ...


class MaterialSearch(Protocol):
    def search(self, run_id: UUID, query: str) -> list[dict]: ...


class SearchIndex(MaterialSearch, Protocol):
    def restore(self, run_id: UUID, materials: list[dict], vector: str | bool | None) -> None: ...
    def restore_snapshot(self, generation: UUID, materials: list[dict], fingerprint: str, scope) -> None: ...
    def write(self, run_id: UUID, materials: list[dict], vector: str | bool | None = False) -> None: ...
    def present(self, index_id: UUID, fingerprint: str | None = None) -> bool: ...
    def mark_snapshot_ready(self, index_id: UUID, fingerprint: str) -> None: ...
    def remove(self, index_id: UUID) -> None: ...
    def discard(self, run_id: UUID) -> None: ...


class Corpus(Protocol):
    def publication(self) -> str: ...
    def search(self, query: str) -> dict: ...
    def originals(self, publication: str) -> tuple[Source, ...]: ...
    def read_original(self, key: str, digest: str) -> bytes: ...


class Demo:
    def __init__(self, registry: Registry, agent: Agent, index: SearchIndex, corpus: Corpus | None = None):
        self.registry = registry
        self.agent = agent
        self.index = index
        self.corpus = corpus
        self._corpus_lock = Lock()

    def search_corpus(self, query: str):
        if self.corpus is None:
            raise Missing("Источник sites не подключён к этому стенду.")
        return self.corpus.search(query)

    def current_corpus(self, mode="deepseek"):
        if self.corpus is None:
            raise Missing("Источник sites не подключён к этому стенду.")
        with self._corpus_lock:
            publication = self.corpus.publication()
            return self._open_publication(publication, date.today(), self.agent.version_for(mode), mode)

    @lru_cache(maxsize=2)
    def _open_publication(self, publication, day, extractor_version, mode):
        files = self.corpus.originals(publication)
        operation = uuid5(NAMESPACE_URL, f"aviahack/sites/{publication}/{day}/{extractor_version}")
        run, _ = self.submit(Submission(operation, day, files, name="Корпус sites", analysis_mode=mode))
        return dict(run_id=run["run_id"], publication=publication, analysis_date=day)

    def _replay(self, summary: dict) -> tuple[dict, bool]:
        # A concurrent caller can see the commit before the first index sync finishes.
        if summary["index_status"] == "pending" and summary["index_error"] is None:
            summary = self.sync(summary["run_id"])
        return summary, False

    def submit(self, job: Submission) -> tuple[dict, bool]:
        replay = self.registry.operation(job.operation_id, job.fingerprint())
        if replay:
            return self._replay(replay)
        key = uuid4()
        files, analysis = self._analyze(job, search_key=key)
        retrieval = analysis.report.get("retrieval", {})
        staged = retrieval.get("indexed") and not retrieval.get("snapshot_key")
        try:
            run = self.registry.publish(job, job.set_id or uuid4(), files, analysis)
        except Exception:
            if staged:
                # A lost commit acknowledgement must not remove the winning run's index.
                try:
                    winner = self.registry.operation(job.operation_id, job.fingerprint())
                except Conflict:
                    winner = None
                winning_search = self.registry.run(winner["run_id"])["report"].get("retrieval", {}) if winner else {}
                if winning_search.get("index_id") != str(key):
                    self.index.discard(key)
            raise
        if not run["created"]:
            if staged:
                self.index.discard(key)
            return self._replay(self.registry.operation(job.operation_id, job.fingerprint()))
        if run.get("prepared"):
            return self.registry.operation(job.operation_id, job.fingerprint()), run["created"]
        return self.sync(run["run_id"]), run["created"]

    def _analyze(self, job: Submission, *, search_key: UUID, require_current=False):
        previous = ()
        old_day = None
        prior_report = {}
        if job.base_run_id is not None:
            base = self.registry.run(job.base_run_id)
            if base["set_id"] != job.set_id:
                raise Conflict("Базовый прогон принадлежит другому комплекту.")
            if require_current and base["head"] != job.base_run_id:
                raise Conflict("Комплект уже изменился. Обновите список редакций.")
            previous = self.registry.sources(job.base_run_id)
            old_day = base["analysis_date"]
            prior_report = base["report"]
        prior_scope = prior_report.get("comparison")
        comparison = None
        if job.include_corpus or prior_scope:
            prior_uploads = tuple(f for f in previous if f.name in prior_scope["uploads"]) if prior_scope else ()
            uploads = job.snapshot(prior_uploads)
            publication, originals, error = pinned_corpus(self.corpus, prior_scope, previous)
            files, comparison = combined_files(uploads, publication, originals, error)
            upload_names = comparison["uploads"]
        else:
            files = job.snapshot(previous)
            upload_names = [f.name for f in files if not f.storage_key]

        prior_state = self.registry.analysis_state(job.base_run_id) if job.base_run_id else None
        try:
            analysis = self.agent.analyze(files, job.analysis_date, previous, old_day, mode=job.analysis_mode,
                                          search_key=search_key, index=self.index, uploads=upload_names, prior_state=prior_state,
                                          snapshots=self.registry, preview=require_current,
                                          search_scope=[comparison["publication"], comparison["status"]] if comparison else None)
            if comparison is not None:
                scope_report(analysis.report, comparison, prior_report)
        except Exception:
            self.index.discard(search_key)
            raise
        if job.base_run_id is not None:
            published = {f["case_id"]: f for f in base["report"]["findings"]}
            for alert in analysis.report.get("alerts", ()):
                prior_id = (alert.get("before") or {}).get("case_id", alert["case_id"])
                if prior_id in published:
                    alert["before"] = published[prior_id]
        return files, analysis

    def preview(self, job: Submission) -> dict:
        key = uuid4()
        _, analysis = self._analyze(job, require_current=True, search_key=key)
        retrieval = analysis.report.get("retrieval", {})
        if retrieval.get("indexed") and not retrieval.get("snapshot_key"):
            self.index.discard(key)
        base = self.registry.run(job.base_run_id)
        names = {job.replace_name, job.files[0].name}
        docs = {f["doc_id"] for f in self.registry.files(job.base_run_id) if f["name"] == job.replace_name}
        docs.add(analysis.versions[job.files[0].name][0])
        return dict(analysis_mode=job.analysis_mode, cards=preview_cards(base["report"], analysis.report, names, docs),
                    warnings=analysis.report.get("warnings", []), coverage=analysis.report.get("coverage"))

    def sync(self, run_id: UUID) -> dict:
        retrieval = self.registry.run(run_id)["report"].get("retrieval", {})
        with self.registry.index_job(run_id) as (materials, finish):
            try:
                fingerprint = retrieval.get("snapshot_key")
                if fingerprint:
                    def rebuild(generation):
                        self.index.restore_snapshot(generation, materials, fingerprint, retrieval.get("search_scope"))
                    acquire(self.registry, self.index, fingerprint, rebuild)
                else:
                    self.index.restore(active_index(self.registry, retrieval, run_id), materials,
                                       retrieval.get("dense_model") or bool(retrieval.get("e5")))
            except IndexUnavailable as error:
                return finish(str(error))
            return finish(None)

    def search(self, run_id: UUID, query: str) -> list[dict]:
        run = self.registry.run(run_id)
        if run["index_status"] != "ready":
            raise IndexUnavailable("Индекс ожидает синхронизации.")
        return self.index.search(active_index(self.registry, run["report"].get("retrieval", {}), run_id), query)

    def original(self, run_id, name):
        run = self.registry.run(run_id)
        scope = run["report"].get("comparison", {})
        ref = next((r for r in scope.get("corpus_files", ()) if r["key"] == name), None)
        if self.corpus and ref and ref.get("storage_key") and name not in scope["uploads"]:
            try:
                data = self.corpus.read_original(ref["storage_key"], ref["sha256"])
                return Source(ref["name"], data)
            except Unavailable:
                pass  # The identical, verified bytes were archived with this run.
        archived = self.registry.source(run_id, name)
        if self.corpus and not scope and archived.storage_key:
            try:
                return Source(name, self.corpus.read_original(archived.storage_key, archived.digest))
            except Unavailable:
                pass
        return archived

    def run_with_documents(self, run_id: UUID, files: list[dict] | None = None) -> dict:
        run = self.registry.run(run_id)
        if files is None:
            files = self.registry.files(run_id)
        by_name = {f["name"]: f for f in files}
        for document in run["report"].get("documents", []):
            source = by_name.get(document.get("source_file"))
            if source:
                for field in ("sha256", "provenance_kind", "title", "source_url", "observed_at", "collection", "original_name"):
                    if field in source:
                        document[field] = source[field]
        return run

    @lru_cache(maxsize=8)
    def reading_coverage(self, run_id: UUID) -> dict:
        run = self.registry.run(run_id)
        stored = run["report"].get("coverage") or {}
        if "recognized" in stored or run["report"]["findings"]:
            return dict(coverage=stored, reconstructed=False)
        files = self.registry.sources(run_id)
        if not files:
            return dict(coverage=stored, reconstructed=False)
        analysis = self.agent.analyze(files, run["analysis_date"], (), None)
        return dict(coverage=analysis.report["coverage"], reconstructed=True)

    def report(self, run_id: UUID) -> dict:
        files = self.registry.files(run_id)
        run = self.run_with_documents(run_id, files)
        return {
            "schema_version": 1,
            "run_id": run["run_id"], "set_id": run["set_id"], "parent_run_id": run["parent_run_id"],
            "analysis_date": run["analysis_date"], "files": files, "report": run["report"],
            "decisions": self.registry.decisions(run_id),
        }

    def review(self, run_id: UUID) -> dict:
        run = self.registry.run(run_id)
        return dict(run_id=run_id, head_id=run["head"], set_id=run["set_id"],
                    cases=[review_case(f) for f in run["report"]["findings"]],
                    items=self.registry.decisions(run_id))

    def cards(self, run_id: UUID) -> list[dict]:
        return cards(self.registry.run(run_id))

    def card(self, run_id: UUID, case_id: str) -> dict:
        for card in self.cards(run_id):
            if card["case_id"] == case_id:
                return card
        raise Missing("Карточка не найдена в этом прогоне.")
