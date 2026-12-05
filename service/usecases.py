from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date
from typing import Protocol
from uuid import UUID, uuid4

from .domain import Analysis, Conflict, IndexUnavailable, Missing, Source, Submission, cards, preview_cards
from .decisions import Decision, review_case


class Registry(Protocol):
    def decisions(self, run_id: UUID) -> list[dict]: ...
    def record_decision(self, run_id: UUID, command: Decision) -> tuple[dict, bool]: ...
    def operation(self, key: UUID, fingerprint: str) -> dict | None: ...
    def run(self, run_id: UUID) -> dict: ...
    def sources(self, run_id: UUID) -> tuple[Source, ...]: ...
    def publish(self, job: Submission, set_id: UUID, files: tuple[Source, ...], result: Analysis) -> dict: ...
    def sets(self) -> list[dict]: ...
    def files(self, run_id: UUID) -> list[dict]: ...
    def source(self, run_id: UUID, name: str) -> Source: ...
    def alerts(self) -> list[dict]: ...
    def mark_read(self, alert_id: UUID) -> dict: ...
    def index_job(self, run_id: UUID) -> AbstractContextManager[tuple[list[dict], Callable]]: ...


class Agent(Protocol):
    def analyze(self, files: tuple[Source, ...], day: date, previous: tuple[Source, ...],
                old_day: date | None) -> Analysis: ...


class MaterialSearch(Protocol):
    def search(self, run_id: UUID, query: str) -> list[dict]: ...


class SearchIndex(MaterialSearch, Protocol):
    def write(self, run_id: UUID, materials: list[dict]) -> None: ...


class Demo:
    def __init__(self, registry: Registry, agent: Agent, index: SearchIndex):
        self.registry = registry
        self.agent = agent
        self.index = index

    def submit(self, job: Submission) -> tuple[dict, bool]:
        replay = self.registry.operation(job.operation_id, job.fingerprint())
        if replay:
            return replay, False
        files, analysis = self._analyze(job)
        run = self.registry.publish(job, job.set_id or uuid4(), files, analysis)
        return self.sync(run["run_id"]), run["created"]

    def _analyze(self, job: Submission, require_current=False):
        previous = ()
        old_day = None
        if job.base_run_id is not None:
            base = self.registry.run(job.base_run_id)
            if base["set_id"] != job.set_id:
                raise Conflict("Базовый прогон принадлежит другому комплекту.")
            if require_current and base["head"] != job.base_run_id:
                raise Conflict("Комплект уже изменился. Обновите список редакций.")
            previous = self.registry.sources(job.base_run_id)
            old_day = base["analysis_date"]
        files = job.snapshot(previous)
        analysis = self.agent.analyze(files, job.analysis_date, previous, old_day)
        if job.base_run_id is not None:
            published = {f["case_id"]: f for f in base["report"]["findings"]}
            for alert in analysis.report.get("alerts", ()):
                prior_id = (alert.get("before") or {}).get("case_id", alert["case_id"])
                if prior_id in published:
                    alert["before"] = published[prior_id]
        return files, analysis

    def preview(self, job: Submission) -> dict:
        _, analysis = self._analyze(job, require_current=True)
        base = self.registry.run(job.base_run_id)
        names = {job.replace_name, job.files[0].name}
        docs = {f["doc_id"] for f in self.registry.files(job.base_run_id) if f["name"] == job.replace_name}
        docs.add(analysis.versions[job.files[0].name][0])
        return dict(cards=preview_cards(base["report"], analysis.report, names, docs),
                    warnings=analysis.report.get("warnings", []), coverage=analysis.report.get("coverage"))

    def sync(self, run_id: UUID) -> dict:
        with self.registry.index_job(run_id) as (materials, finish):
            try:
                self.index.write(run_id, materials)
            except IndexUnavailable as error:
                return finish(str(error))
            return finish(None)

    def search(self, run_id: UUID, query: str) -> list[dict]:
        if self.registry.run(run_id)["index_status"] != "ready":
            raise IndexUnavailable("Индекс ожидает синхронизации.")
        return self.index.search(run_id, query)

    def report(self, run_id: UUID) -> dict:
        run = self.registry.run(run_id)
        return {
            "schema_version": 1,
            "run_id": run["run_id"], "set_id": run["set_id"], "parent_run_id": run["parent_run_id"],
            "analysis_date": run["analysis_date"], "files": self.registry.files(run_id), "report": run["report"],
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
