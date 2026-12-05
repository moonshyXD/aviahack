"""Resolve the active edition and apply its amendments on a specified date."""

from collections import defaultdict
from datetime import date


def _materialize(edition: dict, history: dict, seen: set[str]) -> dict[str, dict]:
    base = edition.get("amendment_base")
    current = {row["section_id"]: row for row in edition["sections"]}
    if not base:
        return current
    if base in seen or base not in history or edition.get("amendment_uncertain"):
        raise ValueError(f"не удалось подтвердить базовую редакцию {base} или область поправки")
    old_date, old_end, old = history[base]
    new_date, _, _ = history[edition["version"]]
    intervening = any(old_date <= start < new_date and other != base
                      for other, (start, _, _) in history.items())
    if old_date >= new_date or (old_end and old_end < new_date) or intervening:
        raise ValueError(f"не установлена непрерывность редакции {base} до даты поправки")
    inherited = _materialize(old, history, seen | {base})
    if set(edition.get("retained", ())) & set(edition.get("removed", ())):
        raise ValueError("поправка одновременно сохраняет и отменяет один пункт")
    for locator in (*edition.get("retained", ()), *edition.get("removed", ())):
        if locator not in inherited:
            raise ValueError(f"указанный в поправке пункт {locator} отсутствует в редакции {base}")
    for locator in edition.get("removed", ()):
        if locator in current:
            raise ValueError(f"поправка одновременно удаляет и задаёт пункт {locator}")
        del inherited[locator]
    inherited = {key: dict(row, version=edition["version"], source_version=row.get("source_version", row["version"]))
                 for key, row in inherited.items() if not key.startswith("@")}
    return inherited | current


def select_editions(records: list[dict], analysis_date: str, *, archive=None) -> tuple[list[dict], list[str]]:
    day = date.fromisoformat(analysis_date)
    by_document = defaultdict(list)
    superseded_on = {}
    for record in records:
        predecessor = record.get("supersedes")
        effective = record.get("effective_from")
        if predecessor and effective:
            superseded_on[predecessor] = min(superseded_on.get(predecessor, effective), effective)
    for record in records:
        end = superseded_on.get(record["doc_id"])
        if end and (not record.get("effective_until") or end < record["effective_until"]):
            record = dict(record, effective_until=end)
        by_document[record["doc_id"]].append(record)
    selected = []
    warnings = []
    for doc, editions in sorted(by_document.items()):
        candidates = []
        versions = set()
        ambiguous = False
        for edition in editions:
            version = edition["version"]
            if version in versions:
                ambiguous = True
            versions.add(version)
            try:
                start = date.fromisoformat(edition["effective_from"]) if edition.get("effective_from") else None
                end = date.fromisoformat(edition["effective_until"]) if edition.get("effective_until") else None
            except (TypeError, ValueError):
                ambiguous = True
                continue
            if start and end and end <= start:
                ambiguous = True
            bounded_before_successors = end and all(
                other is edition or (other.get("effective_from") or "") >= end.isoformat() for other in editions)
            if start is None and len(editions) > 1 and not bounded_before_successors:
                ambiguous = True
            if start is None or start <= day:
                candidates.append((start or date.min, end, edition))
        if ambiguous:
            warnings.append(f"{doc}: нельзя выбрать редакцию на {day}; проверьте версии и даты вступления в силу.")
            continue
        if not candidates:
            warnings.append(f"{doc}: на {day} ещё нет действующей редакции.")
            continue
        latest = max(start for start, _, _ in candidates)
        active = [(end, e) for start, end, e in candidates if start == latest]
        if len(active) != 1:
            warnings.append(f"{doc}: несколько редакций вступили в силу {latest}; требуется решение эксперта.")
            continue
        end, edition = active[0]
        if end and day >= end:
            warnings.append(f"{doc}: выбранная редакция прекратила действие {end}.")
            continue
        prior_versions = sorted(e["version"] for start, _, e in candidates if start < latest)
        history = {e["version"]: (start, end, e) for start, end, e in candidates}
        try:
            rows = _materialize(edition, history, {edition["version"]})
        except ValueError as error:
            warnings.append(f"{doc}: {error}. Требуется решение эксперта.")
            continue
        if archive is not None and prior_versions:
            archive[doc] = {}
            for version in prior_versions:
                try:
                    prior = _materialize(history[version][2], history, {version})
                except ValueError:
                    continue
                archive[doc][version] = list(prior.values())
        selected.extend(dict(row, prior_versions=prior_versions) for row in rows.values())
    return selected, warnings
