from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
import json
from pathlib import PurePath
from uuid import UUID
from agent.domain import align_cases


class Invalid(ValueError):
    pass


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


class Unavailable(Exception):
    pass


class IndexUnavailable(Unavailable):
    pass


def filename(name: str) -> str:
    if not isinstance(name, str) or not name or len(name.encode("utf-8", errors="surrogatepass")) > 240:
        raise Invalid("Некорректное имя файла.")
    if (PurePath(name).name != name or "\\" in name or name.startswith(".")
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in name)):
        raise Invalid("Имя файла должно быть без пути и управляющих символов.")
    if PurePath(name).suffix.lower() not in {".txt", ".md", ".pdf", ".docx"}:
        raise Invalid("Разрешены TXT, Markdown (.md), PDF и DOCX.")
    return name


@dataclass(frozen=True)
class Source:
    name: str
    data: bytes
    source_url: str | None = None
    observed_at: str | None = None
    corpus_title: str | None = None
    storage_key: str | None = None

    @property
    def digest(self) -> str:
        return sha256(self.data).hexdigest()


@dataclass(frozen=True)
class Submission:
    operation_id: UUID
    analysis_date: date
    files: tuple[Source, ...]
    name: str = ""
    set_id: UUID | None = None
    base_run_id: UUID | None = None
    replace_name: str | None = None

    include_corpus: bool = False
    analysis_mode: str = "deepseek"

    def __post_init__(self):
        if self.analysis_mode != "deepseek":
            raise Invalid("Для новой сверки доступен только DeepSeek.")

    def fingerprint(self) -> str:
        file_keys = []
        for source in self.files:
            key = [source.name, source.digest]
            if source.source_url is not None or source.observed_at is not None:
                key.extend([source.source_url, source.observed_at])
            if source.corpus_title is not None:
                key.append(source.corpus_title)
            file_keys.append(key)
        value = [self.name, str(self.set_id), str(self.base_run_id), self.replace_name,
                 self.analysis_date.isoformat(), sorted(file_keys, key=lambda key: key[0])]
        value.append(self.analysis_mode)
        if self.include_corpus:
            value.append("sites")
        return sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()

    def snapshot(self, previous: tuple[Source, ...]) -> tuple[Source, ...]:
        files = {f.name: f for f in previous}
        replaced = None
        if self.replace_name is not None:
            if self.replace_name not in files:
                raise Conflict("Заменяемого файла нет в исходном снимке.")
            replaced = files.pop(self.replace_name)
        for source in self.files:
            if source.name in files:
                raise Invalid("В комплекте уже есть файл с таким именем.")
            if replaced and source.data == replaced.data and source.source_url is None and source.observed_at is None:
                source = replace(replaced, name=source.name)
            files[source.name] = source
        if not files or len(files) > 32 or sum(len(f.data) for f in files.values()) > 16 * 1024**2:
            raise Invalid("Комплект должен содержать от 1 до 32 файлов общим размером до 16 МиБ.")
        return tuple(sorted(files.values(), key=lambda f: f.name))


@dataclass(frozen=True)
class Analysis:
    report: dict
    materials: list[dict]
    versions: dict[str, tuple[str | None, str | None]]
    state: bytes | None = None


def cards(run: dict) -> list[dict]:
    report = run["report"]
    items = {f["case_id"]: dict(before=None, after=f, reason=None) for f in report["findings"]}
    for event in report.get("alerts", []):
        items[event["case_id"]] = {key: event[key] for key in ("before", "after", "reason")}
    return [dict(set_id=run["set_id"], run_id=run["run_id"], case_id=case_id, **item)
            for case_id, item in sorted(items.items())]


def preview_cards(old: dict, new: dict, changed_names: set, changed_docs: set) -> list[dict]:
    events = {event["case_id"]: event for event in new["alerts"]}
    old_findings = {f["case_id"]: f for f in old["findings"]}
    new_findings = {f["case_id"]: f for f in new["findings"]}
    aligned = align_cases({k: f.get("requirement_id", "") for k, f in old_findings.items()},
                          {k: f.get("requirement_id", "") for k, f in new_findings.items()})
    for case_id in (old_findings.keys() - set(aligned.values())) | new_findings.keys():
        if case_id in events:
            continue
        before, after = old_findings.get(aligned.get(case_id, case_id)), new_findings.get(case_id)
        if before is None:
            reason = "new_finding"
        elif after is None:
            reason = "instruction_removed"
        else:
            watches_source = any(changed_docs.intersection(report.get("dependencies", {}).get(case_id, []))
                                 for report in (old, new))
            cites_source = any(e.get("source_file") in changed_names for f in (before, after) for e in f["evidence"])
            if not (watches_source or cites_source):
                continue
            reason = "dependency_rechecked"
        events[case_id] = dict(case_id=case_id, before=before, after=after, reason=reason)
    return [events[key] for key in sorted(events)]
