"""Analyze one immutable manifest, or reuse verified facts from an earlier run."""

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from .domain import Address, Claim, Evidence, Finding, SourceFact, compare_interval
from .ports import CandidateSearch, Entry, Extractor, Knowledge, Section, Snapshot


@dataclass(frozen=True)
class Read:
    tool: str
    doc_id: str
    version: str
    section_id: str


@dataclass
class Work:
    extracted: int = 0
    reused_extractions: int = 0
    checked: int = 0
    reused_findings: int = 0


@dataclass(frozen=True)
class BasisGap:
    subject: str
    content_key: str = ""
    section_id: str = field(default="", compare=False)

    def description(self) -> str:
        if self.section_id:
            return f"{self.subject}, пункт {self.section_id}"
        return self.subject


@dataclass(frozen=True)
class Checked:
    finding: Finding
    watched_docs: frozenset[str]
    gaps: frozenset[BasisGap] = frozenset()

    def decision_key(self) -> tuple:
        f = self.finding
        return f.verdict, f.rule_id, f.recommended_months, self.gaps or f.reason


@dataclass
class Run:
    context_key: tuple[str, ...]
    entries: dict[Address, Entry]
    claims: dict[Address, Claim] = field(default_factory=dict)
    cases: dict[Address, Checked] = field(default_factory=dict)
    trace: list[Read] = field(default_factory=list)
    work: Work = field(default_factory=Work)
    source_texts: dict[Address, str] = field(default_factory=dict)

    def findings(self) -> tuple[Finding, ...]:
        return tuple(sorted((c.finding for c in self.cases.values()), key=lambda f: f.case_id))


def index_manifest(entries: tuple[Entry, ...]) -> dict[Address, Entry]:
    indexed = {}
    versions = {}
    for entry in entries:
        if not isinstance(entry, Entry) or not isinstance(entry.address, Address):
            raise ValueError("В манифесте ожидается запись с адресом пункта.")
        address = entry.address
        fields = (address.doc_id, address.section_id, entry.version, entry.content_key)
        if any(not isinstance(value, str) or not value.strip() for value in fields):
            raise ValueError(f"В манифесте неполный адрес, редакция или ключ содержимого: {entry}.")
        if address in indexed:
            raise ValueError(f"Адрес пункта повторяется в манифесте: {address}.")
        if versions.setdefault(address.doc_id, entry.version) != entry.version:
            raise ValueError(f"В манифесте несколько редакций {address.doc_id}.")
        indexed[address] = entry
    return indexed


class Reader:
    def __init__(self, snapshot: Snapshot, run: Run):
        self.snapshot = snapshot
        self.run = run

    def read(self, address: Address, tool: str) -> Section:
        expected = self.run.entries.get(address)
        if expected is None:
            raise ValueError(f"Пункт отсутствует в манифесте: {address}.")
        location = f"{address.doc_id}, пункт {address.section_id}, редакция {expected.version}"
        try:
            section = self.snapshot.read(address)
        except (KeyError, OSError) as exc:
            raise ValueError(f"Не удалось прочитать {location}: {exc}") from exc
        if not isinstance(section, Section) or section.entry != expected:
            raise ValueError(f"Ответ источника расходится с манифестом: {location}.")
        if not isinstance(section.text, str) or not section.text.strip():
            raise ValueError(f"Отсутствует текст пункта: {location}.")
        if self.run.source_texts.setdefault(address, section.text) != section.text:
            raise ValueError(f"Текст изменился при том же ключе содержимого: {location}.")
        self.run.trace.append(Read(tool, address.doc_id, section.entry.version, address.section_id))
        return section

    def evidence(self, address: Address, quote: str, role: str) -> Evidence:
        section = self.read(address, "verify_quote")
        if not section.contains_quote(quote):
            raise ValueError(f"Цитата расходится с текстом пункта {address}.")
        return Evidence(address.doc_id, section.entry.version, address.section_id, quote, role)


def source_fact(address: Address, run: Run, reader: Reader) -> SourceFact:
    claim = run.claims[address]
    roles = {"instruction": "target_instruction", "general": "general_requirement"}
    evidence = reader.evidence(address, claim.quote, roles.get(claim.kind, "exception"))
    return SourceFact(claim, evidence)


def check_instruction(
    address: Address, run: Run, reader: Reader, search: CandidateSearch,
    documents: Mapping[str, list[Address]],
) -> Checked:
    target = source_fact(address, run, reader)
    claim = target.claim
    candidates = {hit for hit in search.search(claim) if isinstance(hit, Address) and hit in run.entries}
    watched = set(claim.references)
    gaps = []
    general = []
    appendix_ids = set()
    for doc in claim.references:
        candidates.update(documents.get(doc, ()))
    for candidate in sorted(candidates):
        basis = run.claims[candidate]
        if candidate.doc_id in watched and basis.kind == "general" and basis.covers(claim):
            general.append(source_fact(candidate, run, reader))
            appendix_ids.update(basis.references)
    if not general:
        gaps.extend(BasisGap(doc) for doc in claim.references or ("ссылка на регламент",))
    for doc in sorted(appendix_ids):
        linked_sections = documents.get(doc, ())
        candidates.update(linked_sections)
        if not any(run.claims[k].kind in {"exception", "denial"} for k in linked_sections):
            gaps.append(BasisGap(doc))
    if general and not appendix_ids:
        candidates.update(
            key for key, fact in run.claims.items() if fact.kind == "exception" and fact.covers(claim)
        )
    exceptions = []
    for candidate in sorted(candidates):
        source = run.claims[candidate]
        linked = candidate.doc_id in appendix_ids
        if linked and source.kind == "unknown":
            gaps.append(BasisGap(candidate.doc_id, run.entries[candidate].content_key, candidate.section_id))
        if source.kind not in {"exception", "denial"} or not source.covers(claim):
            continue
        if linked:
            exceptions.append(source_fact(candidate, run, reader))
        elif general and not appendix_ids and source.kind == "exception":
            exceptions.append(source_fact(candidate, run, reader))
            gaps.append(BasisGap(f"связь регламента с приложением {candidate.doc_id}"))
    finding = compare_interval(target, tuple(general), tuple(exceptions), tuple(g.description() for g in gaps))
    decisive_gaps = frozenset(gaps) if claim.months is not None else frozenset()
    return Checked(finding, frozenset(watched | appendix_ids), decisive_gaps)


@dataclass(frozen=True)
class Impact:
    addresses: set[Address]
    documents: set[str]
    scopes: set[tuple[str, str]]

    @classmethod
    def between(cls, previous: Run, current: Run) -> "Impact":
        old_docs = {key.doc_id for key in previous.entries}
        new_docs = {key.doc_id for key in current.entries}

        def appendix_documents(run: Run) -> set[str]:
            return {k.doc_id for k, c in run.claims.items() if c.kind in {"exception", "denial"}}

        changed_appendices = appendix_documents(previous) ^ appendix_documents(current)
        impact = cls(set(), (old_docs ^ new_docs) | changed_appendices, set())
        for address in previous.entries.keys() | current.entries.keys():
            old = previous.entries.get(address)
            new = current.entries.get(address)
            if old and new and old.content_key == new.content_key:
                continue
            impact.addresses.add(address)
            for view in (previous, current):
                fact = view.claims.get(address)
                if fact is None or fact.kind == "instruction":
                    continue
                if fact.kind == "unknown":
                    impact.documents.add(address.doc_id)
                else:
                    impact.scopes.add((fact.object_id, fact.variant))
        return impact

    def affects(self, address: Address, claim: Claim, prior: Checked) -> bool:
        if address in self.addresses or self.documents & prior.watched_docs:
            return True
        if (claim.object_id, "") in self.scopes or (claim.object_id, claim.variant) in self.scopes:
            return True
        return any(Address(e.doc_id, e.section_id) in self.addresses for e in prior.finding.evidence)


def refresh(prior: Checked, reader: Reader) -> Checked:
    evidence = tuple(
        reader.evidence(Address(e.doc_id, e.section_id), e.quote, e.role)
        for e in prior.finding.evidence
    )
    return replace(prior, finding=replace(prior.finding, evidence=evidence))


class Analyzer:
    def __init__(
        self, knowledge: Knowledge, extractor: Extractor,
        search_factory: Callable[[Mapping[Address, Claim]], CandidateSearch],
    ):
        self.knowledge = knowledge
        self.extractor = extractor
        self.search_factory = search_factory

    def analyze(self, snapshot: Snapshot, previous: Run | None = None) -> Run:
        key = (
            snapshot.analysis_date, self.knowledge.fingerprint, self.knowledge.catalog_version,
            self.extractor.version, "interval-policy-v2",
        )
        if previous and previous.context_key != key:
            previous = None
        run = Run(key, index_manifest(snapshot.manifest()))
        reader = Reader(snapshot, run)
        documents = defaultdict(list)
        for address, entry in sorted(run.entries.items()):
            documents[address.doc_id].append(address)
            old_entry = previous.entries.get(address) if previous else None
            if old_entry and old_entry.content_key == entry.content_key:
                run.source_texts[address] = previous.source_texts[address]
                run.claims[address] = previous.claims[address]
                run.work.reused_extractions += 1
            else:
                section = reader.read(address, "extract_section")
                claim = self.extractor.extract(section, self.knowledge)
                if not section.contains_quote(claim.quote):
                    raise ValueError(f"Извлечение содержит неподтверждённую цитату: {address}.")
                run.claims[address] = claim
                run.work.extracted += 1

        search = self.search_factory(run.claims)
        impact = Impact.between(previous, run) if previous else None
        case_ids = set()
        for address, claim in sorted(run.claims.items()):
            if claim.kind != "instruction":
                continue
            if address.section_id in case_ids:
                raise ValueError(f"case_id инструкции должен быть уникален: {address.section_id}.")
            case_ids.add(address.section_id)
            prior = previous.cases.get(address) if previous else None
            if prior and impact and not impact.affects(address, claim, prior):
                run.cases[address] = refresh(prior, reader)
                run.work.reused_findings += 1
            else:
                run.cases[address] = check_instruction(address, run, reader, search, documents)
                run.work.checked += 1
        return run


@dataclass(frozen=True)
class Alert:
    case_id: str
    reason: str
    before: Finding | None
    after: Finding | None


def supporting_facts(run: Run, finding: Finding) -> set:
    facts = set()
    for evidence in finding.evidence:
        if evidence.role == "target_instruction":
            continue
        claim = run.claims[Address(evidence.doc_id, evidence.section_id)]
        facts.add((evidence.doc_id, evidence.role, replace(claim, quote="")))
    return facts


def alerts(old: Run, new: Run) -> tuple[Alert, ...]:
    changes = []
    previous = {case.finding.case_id: case for case in old.cases.values()}
    current = {case.finding.case_id: case for case in new.cases.values()}
    for case_id in sorted(previous.keys() | current.keys()):
        before = previous[case_id].finding if case_id in previous else None
        after = current[case_id].finding if case_id in current else None
        if after is None:
            reason = "instruction_removed"
        elif before is None:
            if after.verdict == "compatible":
                continue
            reason = "new_finding"
        elif previous[case_id].decision_key() != current[case_id].decision_key():
            reason = "decision_changed"
        elif supporting_facts(old, before) - supporting_facts(new, after):
            reason = "evidence_lost"
        else:
            continue
        changes.append(Alert(case_id, reason, before, after))
    return tuple(changes)


@dataclass(frozen=True)
class Revision:
    incremental: Run
    reference: Run
    notifications: tuple[Alert, ...]
    equivalent: bool


def revise(analyzer: Analyzer, old: Snapshot, new: Snapshot) -> Revision:
    previous = analyzer.analyze(old)
    incremental = analyzer.analyze(new, previous)
    reference = analyzer.analyze(new)
    changes = alerts(previous, incremental)
    same = incremental.findings() == reference.findings() and changes == alerts(previous, reference)
    return Revision(incremental, reference, changes, same)
