"""Analyze one immutable manifest, or reuse verified facts from an earlier run."""

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
import json

from .domain import Address, Claim, Evidence, Finding, SourceFact, align_cases, compare_interval
from .norms import compare_norms, norm_scope
from .peer_instructions import peer_findings
from .ports import CandidateSearch, EditionArchive, Entry, Extractor, Knowledge, Section, Snapshot
from .review import ReviewPolicy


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
        required = f.expert_review.required if f.expert_review is not None else f.verdict == "needs_expert"
        return f.verdict, f.rule_id, f.type, f.recommended_months, f.proposal, required, self.gaps or (
            f.reason if f.verdict == "needs_expert" else ""
        )


@dataclass
class Run:
    context_key: tuple[str, ...]
    entries: dict[Address, Entry]
    claims: dict[Address, Claim] = field(default_factory=dict)
    cases: dict[Address, Checked] = field(default_factory=dict)
    trace: list[Read] = field(default_factory=list)
    work: Work = field(default_factory=Work)
    source_texts: dict[Address, str] = field(default_factory=dict)
    peer_cases: tuple[Checked, ...] = ()

    def findings(self) -> tuple[Finding, ...]:
        return tuple(sorted((c.finding for c in self.results()), key=lambda f: f.case_id))

    def results(self) -> tuple[Checked, ...]:
        grouped = {e.address for c in self.peer_cases for e in c.finding.evidence if e.role == "peer_instruction"}
        return tuple(case for address, case in self.cases.items() if address not in grouped) + self.peer_cases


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
        self._archives: dict[tuple[str, str], Reader] = {}

    def previous_edition(self, document: str, version: str) -> "Reader | None":
        if not isinstance(self.snapshot, EditionArchive):
            return None
        key = (document, version)
        if key not in self._archives:
            snapshot = self.snapshot.previous_edition(document, version)
            if snapshot is None:
                return None
            archived = Run(self.run.context_key, index_manifest(snapshot.manifest()), trace=self.run.trace)
            self._archives[key] = Reader(snapshot, archived)
        return self._archives[key]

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
        self.run.trace.append(Read(tool, address.doc_id, section.entry.source_version or section.entry.version,
                                   address.section_id))
        return section

    def evidence(self, address: Address, quote: str, role: str) -> Evidence:
        section = self.read(address, "verify_quote")
        if not section.contains_quote(quote):
            raise ValueError(f"Цитата расходится с текстом пункта {address}.")
        return Evidence(address.doc_id, section.entry.source_version or section.entry.version, address.section_id, quote, role,
                        section.entry.source_file, address.fragment, section.entry.scope_quote)


def source_fact(address: Address, run: Run, reader: Reader) -> SourceFact:
    claim = run.claims[address]
    roles = {"instruction": "target_instruction", "general": "general_requirement", "edition": "edition"}
    evidence = reader.evidence(address, claim.quote, roles.get(claim.kind, "exception"))
    return SourceFact(claim, evidence)


def cited_sections(doc: str, section: str, version: str, run: Run,
                   documents: Mapping[str, list[Address]]) -> tuple[Address, ...]:
    return tuple(a for a in documents.get(doc, ())
                 if (not section or a.section_id == section)
                 and (not version or version in {run.entries[a].version, run.entries[a].source_version}))


def supporting_requirements(instruction: Claim, roots: list[SourceFact], run: Run, reader: Reader,
                           documents: Mapping[str, list[Address]]):
    """Trace the supporting clauses of exceptions and apply their explicit overrides."""
    facts, links = {}, defaultdict(set)
    watched, expanded, overridden = set(), set(), set()
    gaps = []
    pending = [root for root in roots if root.claim.kind == "exception" and root.claim.covers(instruction)
               and instruction.variant not in root.claim.excluded_variants]
    while pending:
        parent = pending.pop()
        origin = parent.evidence.address
        if origin in expanded:
            continue
        expanded.add(origin)
        for doc in parent.claim.references:
            watched.add(doc)
            matches = cited_sections(doc, parent.claim.reference_section, parent.claim.reference_version, run, documents)
            is_exception = doc in parent.claim.exception_references
            found_requirement = False
            applicable = False
            for address in matches:
                entry, claim = run.entries[address], run.claims[address]
                if claim.kind == "unknown" or (claim.kind == "denial" and claim.covers(instruction)):
                    gaps.append(BasisGap(doc, entry.content_key, address.section_id))
                if claim.kind not in {"exception", "general"}:
                    continue
                found_requirement = True
                if claim.missing_scope(instruction):
                    gaps.append(BasisGap(f"условия применения {doc}", entry.content_key, address.section_id))
                if not claim.covers(instruction) or instruction.variant in claim.excluded_variants:
                    continue
                applicable = True
                source = source_fact(address, run, reader)
                facts[address] = replace(source, evidence=replace(source.evidence, role="supporting_requirement"))
                links[origin].add(address)
                if parent.claim.overrides_reference:
                    overridden.add(address)
                if is_exception and claim.kind == "exception":
                    overridden.add(origin)
                pending.append(source)
            if not found_requirement or (not applicable and not is_exception):
                gaps.append(BasisGap(f"применимое основание в {doc}", section_id=parent.claim.reference_section))
    try:
        tuple(TopologicalSorter(links).static_order())
    except CycleError:
        gaps.append(BasisGap("цикл ссылок между основаниями"))
    return [facts[a] for a in sorted(facts)], watched, gaps, frozenset(overridden)


def check_instruction(
    address: Address, run: Run, reader: Reader, search: CandidateSearch,
    documents: Mapping[str, list[Address]], policy: ReviewPolicy,
) -> Checked:
    target = source_fact(address, run, reader)
    claim = target.claim
    candidates = {hit for hit in search.search(claim) if isinstance(hit, Address) and hit in run.entries}
    watched = set(claim.references)
    gaps = []
    general = []
    different_parameters = []
    unreadable = []
    for section_id in claim.context_sections:
        locator = Address(address.doc_id, section_id)
        if locator in run.claims and (claim.aircraft_scope or run.claims[locator].parameter == "section_context"):
            unreadable.append(reader.evidence(locator, run.claims[locator].quote, "applicability_context"))
    appendix_ids = set()
    appendix_sections = set()
    for doc in claim.references:
        if doc not in documents:
            gaps.append(BasisGap(doc))
        candidates.update(documents.get(doc, ()))
    for candidate in sorted(candidates):
        basis = run.claims[candidate]
        explicit = candidate.doc_id in claim.references
        inferred = not claim.references and bool(run.entries[address].source_file)
        if claim.reference_section and explicit and candidate.section_id != claim.reference_section:
            continue
        unknown_candidate = explicit or (candidate.fragment and inferred)
        if unknown_candidate and basis.kind == "unknown" and (basis.covers(claim) or basis.missing_scope(claim)
                or (not candidate.fragment and claim.reference_section == candidate.section_id)):
            gaps.append(BasisGap(candidate.doc_id, run.entries[candidate].content_key, candidate.section_id))
            unreadable.append(reader.evidence(candidate, basis.quote, "unresolved_requirement"))
        if (explicit or inferred) and basis.kind == "general":
            missing = basis.missing_scope(claim)
            if missing:
                detail = (basis.variant or basis.model).upper()
                gaps.append(BasisGap(f"{missing} {detail} для {candidate.doc_id}", section_id=candidate.section_id))
            if missing or basis.covers(claim):
                general.append(source_fact(candidate, run, reader))
                if basis.ambiguous_variant and (not claim.variant or claim.variant == basis.ambiguous_variant):
                    gaps.append(BasisGap(f"область исключения {basis.ambiguous_variant.upper()}",
                                         section_id=candidate.section_id))
                watched.add(candidate.doc_id)
                for section_id in basis.context_sections:
                    locator = Address(candidate.doc_id, section_id)
                    if locator in run.claims:
                        context = run.claims[locator]
                        role = "alternative_method" if context.parameter == "alternative_method" else "applicability_context"
                        unreadable.append(reader.evidence(locator, context.quote, role))
                    else:
                        gaps.append(BasisGap(candidate.doc_id, section_id=section_id))
                for doc in basis.references:
                    if basis.overrides_reference and basis.reference_section and doc in claim.references:
                        if not cited_sections(doc, basis.reference_section, basis.reference_version, run, documents):
                            gaps.append(BasisGap(doc, section_id=basis.reference_section))
                        continue
                    appendix_ids.add(doc)
                    sections = cited_sections(doc, basis.reference_section, basis.reference_version, run, documents)
                    appendix_sections.update(sections)
                    if not any(run.claims[a].kind in {"exception", "denial"} for a in sections):
                        gaps.append(BasisGap(doc, section_id=basis.reference_section))
            elif (explicit or inferred) and basis.parameter != claim.parameter and basis.covers(replace(claim, parameter=basis.parameter)):
                different_parameters.append(reader.evidence(candidate, basis.quote, "different_parameter"))
    if not general:
        gaps.extend(BasisGap(doc) for doc in claim.references or ("ссылка на регламент",))
    candidates.update(appendix_sections)
    if general and not appendix_ids:
        candidates.update(
            key for key, fact in run.claims.items()
            if fact.kind == "exception" and (fact.covers(claim) or fact.missing_scope(claim))
        )
    exceptions = []
    for candidate in sorted(candidates):
        source = run.claims[candidate]
        linked = candidate in appendix_sections
        if linked and source.kind == "unknown":
            gaps.append(BasisGap(candidate.doc_id, run.entries[candidate].content_key, candidate.section_id))
        if source.kind not in {"exception", "denial"}:
            continue
        missing = source.missing_scope(claim)
        if missing and (linked or (general and not appendix_ids and source.kind == "exception")):
            gaps.append(BasisGap(f"{missing} для {candidate.doc_id}", section_id=candidate.section_id))
            exceptions.append(source_fact(candidate, run, reader))
            watched.add(candidate.doc_id)
            continue
        if not source.covers(claim):
            continue
        replaces_general = (source.overrides_reference and candidate.doc_id in claim.references
                            and any(f.evidence.doc_id in source.references for f in general))
        if linked or replaces_general:
            exceptions.append(source_fact(candidate, run, reader))
        elif general and not appendix_ids and source.kind == "exception":
            exceptions.append(source_fact(candidate, run, reader))
            gaps.append(BasisGap(f"связь регламента с приложением {candidate.doc_id}"))
    supporting, linked_docs, linked_gaps, overridden = supporting_requirements(claim, exceptions, run, reader, documents)
    watched.update(linked_docs)
    gaps.extend(linked_gaps)
    overridden |= {older.evidence.address for parent in general if parent.claim.overrides_reference
                   for older in general if older.evidence.doc_id in parent.claim.references
                   and older.evidence.section_id == parent.claim.reference_section}
    calibration = []
    for fact in (*general, *exceptions):
        if fact.claim.unit == "tick":
            for key in documents.get(fact.evidence.doc_id, ()):
                coefficient = run.claims[key]
                if (coefficient.kind == "general" and coefficient.parameter == "unit:tick"
                        and coefficient.covers(replace(claim, parameter="unit:tick"))):
                    calibration.append(source_fact(key, run, reader))
    finding = compare_interval(target, tuple(general), tuple(exceptions), tuple(g.description() for g in gaps),
                               policy, tuple(supporting), overridden, tuple(calibration), tuple(unreadable))
    if not general and different_parameters and not unreadable:
        question = ("Какой пункт устанавливает интервал проверки для этого объекта?" if claim.parameter == "interval"
                    else "Какой пункт нормирует именно тот параметр, который указан в инструкции?")
        if claim.parameter.startswith("interval:"):
            question = f"Какой пункт устанавливает периодичность {claim.parameter.partition(':')[2]} для этого объекта?"
        finding = replace(finding, evidence=(*finding.evidence, *different_parameters),
                          expert_review=policy.assess(finding.type, finding.verdict, "different_parameter", question),
                          reason="В указанном основании нормируется другой параметр. Нужно основание для требования инструкции.")
    decisive_gaps = frozenset(gaps) if claim.months is not None or claim.amount else frozenset()
    return Checked(finding, frozenset(watched | appendix_ids), decisive_gaps)


def check_revision(address: Address, run: Run, reader: Reader,
                   documents: Mapping[str, list[Address]], case_id: str, policy: ReviewPolicy) -> Checked:
    target = source_fact(address, run, reader)
    claim = target.claim
    sources = [target.evidence]
    reference = claim.references[0] if claim.references else ""
    expected = claim.reference_version
    candidates = documents.get(reference, ())
    section = next((key for key in candidates if key.section_id == claim.reference_section), None)
    heading = next((key for key in candidates if run.claims[key].kind == "edition"), None)
    verdict, rule, severity, confidence = "needs_expert", "missing_evidence", "review", "low"
    proposal = None
    reason = f"Для ссылки на {reference} нужна подтверждённая редакция на дату анализа."
    if section is not None:
        sources.append(source_fact(section, run, reader).evidence)
    unreadable = next((run.entries[key] for key in (section, heading if expected else None)
                       if key is not None and run.entries[key].read_issue), None)
    if unreadable:
        reason = f"Для подтверждения ссылки нужно сверить оригинал {reference}. {unreadable.read_issue}"
    elif claim.reference_section and not section:
        reason = f"В выбранной редакции {reference} не найден указанный пункт {claim.reference_section}."
    elif not expected and section is not None:
        verdict, rule, severity, confidence = "compatible", "current_reference", "info", "high"
        reason = f"Пункт {claim.reference_section} документа {reference} найден в выбранной редакции."
    elif heading is not None and expected:
        record = run.entries[heading]
        sources.append(source_fact(heading, run, reader).evidence)
        if expected == record.version or (section and run.entries[section].source_version == expected):
            verdict, rule, severity, confidence = "compatible", "current_reference", "info", "high"
            reason = f"Ссылка указывает на выбранную редакцию {reference} {expected}."
        elif expected in record.prior_versions:
            verdict, rule, severity, confidence = "conflict", "obsolete_reference", "high", "high"
            reason = f"В ссылке редакция {expected}. На дату анализа действует редакция {record.version}."
            if record.effective_quote:
                sources.append(reader.evidence(heading, record.effective_quote, "effective_date"))
                reason += f" Дата вступления в силу указана в источнике: «{record.effective_quote}»."
            proposal = f"Проверить применимость пункта и обновить ссылку на {reference}, редакцию {record.version}."
        else:
            reason = f"Выбрана редакция {record.version}; статус указанной редакции {expected} не подтверждён."
    review = policy.assess("revision", verdict, "uncertain_revision" if verdict == "needs_expert" else "",
                           f"Какая редакция документа {reference} и какой пункт применимы на дату проверки?")
    finding = Finding(case_id, verdict, rule, None, tuple(sources), reason, "revision", severity,
                      confidence, proposal, review)
    return Checked(finding, frozenset((reference,)))


def check_obsolete_requirement(claim: Claim, reference: Checked, current: Checked, reader: Reader,
                               extractor: Extractor, knowledge: Knowledge) -> Checked:
    old_evidence = []
    archive = reader.previous_edition(claim.references[0], claim.reference_version)
    if archive:
        for address in archive.run.entries:
            if address.doc_id != claim.references[0] or (claim.reference_section and address.section_id != claim.reference_section):
                continue
            if address not in archive.run.claims:
                section = archive.read(address, "read_previous_edition")
                archive.run.claims[address] = extractor.extract(section, knowledge)
            old = archive.run.claims[address]
            if (old.kind == "general" and old.covers(claim) and claim.variant not in old.excluded_variants
                    and (not old.condition or old.condition.casefold() == claim.condition.casefold())):
                old_evidence.append(archive.evidence(address, old.quote, "previous_requirement"))

    revision, content = reference.finding, current.finding
    evidence = tuple(dict.fromkeys((*revision.evidence, *old_evidence, *content.evidence)))
    proposal = " ".join(p for p in (revision.proposal, content.proposal) if p)
    review = content.expert_review if content.expert_review and content.expert_review.required else revision.expert_review
    finding = replace(revision, evidence=evidence, reason=f"{revision.reason} {content.reason}",
                      proposal=proposal, recommended_months=content.recommended_months, expert_review=review)
    return Checked(finding, reference.watched_docs | current.watched_docs, reference.gaps | current.gaps)


@dataclass(frozen=True)
class Impact:
    addresses: set[Address]
    documents: set[str]
    scopes: set[tuple[str, str, str]]
    editions: set[str]
    changed_values: set[Address]

    @classmethod
    def between(cls, previous: Run, current: Run) -> "Impact":
        old_docs = {key.doc_id for key in previous.entries}
        new_docs = {key.doc_id for key in current.entries}

        def appendix_documents(run: Run) -> set[str]:
            return {k.doc_id for k, c in run.claims.items() if c.kind in {"exception", "denial"}}

        changed_appendices = appendix_documents(previous) ^ appendix_documents(current)
        impact = cls(set(), (old_docs ^ new_docs) | changed_appendices, set(), set(), set())
        for address in previous.entries.keys() | current.entries.keys():
            old = previous.entries.get(address)
            new = current.entries.get(address)
            if old and new and (old.version, old.prior_versions, old.source_version) != (
                new.version, new.prior_versions, new.source_version
            ):
                impact.editions.add(address.doc_id)
            if old and new and old.content_key == new.content_key and previous.claims[address] == current.claims[address]:
                continue
            impact.addresses.add(address)
            before, after = previous.claims.get(address), current.claims.get(address)
            if address.fragment and before and after and before.kind == after.kind == "general" and (
                replace(before, quote=after.quote, amount=after.amount, months=after.months) == after
            ):
                impact.changed_values.add(address)
                continue
            for view in (previous, current):
                fact = view.claims.get(address)
                if fact is None or fact.kind == "instruction":
                    continue
                if fact.kind == "unknown" and not address.fragment:
                    impact.documents.add(address.doc_id)
                else:
                    parameter = fact.parameter if address.fragment and fact.kind != "denial" else ""
                    impact.scopes.add((fact.object_id, fact.variant, parameter))
                    impact.scopes.update((fact.object_id, variant, parameter) for variant in fact.excluded_variants)
        # A dependency may itself name a particular edition or point. Its own
        # text can stay identical while the target of that citation changes.
        changed_clauses = {
            address for address, claim in previous.claims.items()
            if (claim.reference_version and impact.editions.intersection(claim.references))
            or impact.changed_reference(claim)
        }
        impact.addresses.update(changed_clauses)
        return impact

    def changed_reference(self, claim: Claim) -> bool:
        return bool(claim.reference_section) and any(
            a.doc_id in claim.references and a.section_id == claim.reference_section for a in self.addresses)

    def affects(self, address: Address, claim: Claim, prior: Checked) -> bool:
        if address in self.addresses or self.documents & prior.watched_docs:
            return True
        if (claim.reference_version or claim.reference_section) and self.editions & prior.watched_docs:
            return True
        if self.changed_reference(claim) and (claim.parameter == "revision" or prior.finding.verdict == "needs_expert"):
            return True
        if any(obj == claim.object_id and (not variant or not claim.variant or variant == claim.variant)
               and (not parameter or parameter == claim.parameter or prior.finding.verdict == "needs_expert")
               for obj, variant, parameter in self.scopes):
            return True
        return any(e.address in self.addresses and not (e.role == "different_parameter" and e.address in self.changed_values)
                   for e in prior.finding.evidence)


def refresh(prior: Checked, reader: Reader) -> Checked:
    evidence = []
    for e in prior.finding.evidence:
        source = reader
        if e.role == "previous_requirement":
            target = next(item for item in prior.finding.evidence if item.role == "target_instruction")
            source = reader.previous_edition(e.doc_id, reader.run.claims[target.address].reference_version)
            if source is None:
                raise ValueError(f"Недоступна указанная в карточке редакция {e.doc_id}.")
        quote = reader.run.claims[e.address].quote if e.role == "different_parameter" else e.quote
        evidence.append(source.evidence(e.address, quote, e.role))
    return replace(prior, finding=replace(prior.finding, evidence=tuple(evidence)))


def check_standalone_norms(run: Run, previous: Run | None, reader: Reader, policy: ReviewPolicy,
                           search: CandidateSearch, norm_files: set[str] | None) -> None:
    def scope_for(address):
        claim = run.claims[address]
        contexts = (run.claims.get(Address(address.doc_id, section)) for section in claim.context_sections)
        grounded = all(context and context.kind == "context" and context.parameter == "section_context"
                       for context in contexts)
        return norm_scope(claim, verified_context=grounded)

    groups = defaultdict(set)
    for address, claim in sorted(run.claims.items()):
        scope = scope_for(address)
        if scope is None or (norm_files is not None and run.entries[address].source_file not in norm_files):
            continue
        groups[scope].add(address)
        if norm_files is not None:
            for hit in search.search(claim):
                if hit in run.claims and scope_for(hit) == scope:
                    groups[scope].add(hit)

    covered_by = defaultdict(set)
    for case in run.results():
        for item in case.finding.evidence:
            if item.role == "general_requirement":
                covered_by[item.address].add(case.finding.case_id)

    for scope, members in groups.items():
        addresses = sorted(members)
        documents = frozenset(a.doc_id for a in addresses)
        if len(documents) < 2 or set.intersection(*(covered_by[a] for a in addresses)):
            continue
        anchor = addresses[0]
        case_id = "norms-" + sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()
        prior = previous.cases.get(anchor) if previous else None
        if (previous and prior and prior.finding.case_id == case_id
                and [e.address for e in prior.finding.evidence] == addresses
                and all(previous.entries[a].content_key == run.entries[a].content_key for a in addresses)):
            run.cases[anchor] = refresh(prior, reader)
            run.work.reused_findings += 1
            continue
        facts = tuple(source_fact(a, run, reader) for a in addresses)
        finding = replace(compare_norms(case_id, facts, policy), object_id=facts[0].claim.object_id)
        contexts = dict.fromkeys(Address(a.doc_id, sec) for a in addresses for sec in run.claims[a].context_sections)
        if contexts:
            citations = tuple(reader.evidence(a, run.claims[a].quote, "applicability_context") for a in contexts)
            finding = replace(finding, evidence=(*finding.evidence, *citations))
        run.cases[anchor] = Checked(finding, documents)
        run.work.checked += 1


def compare_unreferenced_instructions(run, policy, norm_files):
    candidates = []
    for address, checked in run.cases.items():
        claim = run.claims[address]
        if claim.kind != "instruction" or checked.gaps != {BasisGap("ссылка на регламент")}:
            continue
        evidence = checked.finding.evidence
        if not evidence or evidence[0].role != "target_instruction" or not evidence[0].source_file:
            continue
        if norm_files is not None and evidence[0].source_file not in norm_files:
            continue
        if any(e.role != "applicability_context" for e in evidence[1:]):
            continue
        if set(claim.context_sections) != {e.section_id for e in evidence[1:]}:
            continue
        candidates.append((claim, evidence[0], evidence[1:]))
    return tuple(Checked(f, frozenset(e.doc_id for e in f.evidence)) for f in peer_findings(candidates, policy))


class Analyzer:
    def __init__(
        self, knowledge: Knowledge, extractor: Extractor,
        search_factory: Callable[[Mapping[Address, Claim]], CandidateSearch],
    ):
        self.knowledge = knowledge
        self.extractor = extractor
        self.search_factory = search_factory

    def analyze(self, snapshot: Snapshot, previous: Run | None = None, *, norm_files: set[str] | None = None) -> Run:
        key = (
            snapshot.analysis_date, self.knowledge.fingerprint, self.knowledge.catalog_version,
            self.extractor.version, "document-policy-v12",
        )
        if previous and previous.context_key[1:] != key[1:]:
            previous = None
        run = Run(key, index_manifest(snapshot.manifest()))
        reader = Reader(snapshot, run)
        documents = defaultdict(list)
        ordered = sorted(run.entries.items())
        if norm_files:
            # Give uploaded clauses the extraction budget before the reference corpus.
            ordered.sort(key=lambda row: row[1].source_file not in norm_files)
        for address, entry in ordered:
            documents[address.doc_id].append(address)
            old_entry = previous.entries.get(address) if previous else None
            if old_entry and old_entry.content_key == entry.content_key and not previous.claims[address].retry_extraction:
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
            case_id = run.entries[address].case_id or address.section_id
            if case_id in case_ids:
                raise ValueError(f"case_id инструкции должен быть уникален: {case_id}.")
            case_ids.add(case_id)
            prior = previous.cases.get(address) if previous else None
            if prior and impact and prior.finding.case_id == case_id and not impact.affects(address, claim, prior):
                run.cases[address] = refresh(prior, reader)
                run.work.reused_findings += 1
            else:
                reference = None
                if claim.reference_version or claim.reference_section or claim.parameter == "revision":
                    reference = check_revision(address, run, reader, documents, case_id, self.knowledge.review_policy)
                if (reference and reference.finding.rule_id == "obsolete_reference" and claim.parameter != "revision"
                        and (claim.months is not None or claim.amount)):
                    checked = check_instruction(address, run, reader, search, documents, self.knowledge.review_policy)
                    run.cases[address] = check_obsolete_requirement(claim, reference, checked, reader,
                                                                     self.extractor, self.knowledge)
                elif reference and (claim.parameter == "revision" or reference.finding.verdict != "compatible"):
                    run.cases[address] = reference
                else:
                    checked = check_instruction(address, run, reader, search, documents, self.knowledge.review_policy)
                    evidence = checked.finding.evidence
                    if reference:
                        evidence = tuple(dict.fromkeys((*evidence, *reference.finding.evidence)))
                    run.cases[address] = replace(checked, finding=replace(checked.finding, case_id=case_id,
                                                                          evidence=evidence))
                run.work.checked += 1
            checked = run.cases[address]
            identity = run.entries[address].requirement_id or case_id
            run.cases[address] = replace(checked, finding=replace(checked.finding, requirement_id=identity,
                                                                  object_id=claim.object_id))
        check_standalone_norms(run, previous, reader, self.knowledge.review_policy, search, norm_files)
        run.peer_cases = compare_unreferenced_instructions(run, self.knowledge.review_policy, norm_files)
        return run


@dataclass(frozen=True)
class Alert:
    case_id: str
    reason: str
    before: Finding | None
    after: Finding | None


def supporting_facts(run: Run, finding: Finding) -> set:
    facts = set()
    target = next((e for e in finding.evidence if e.role == "target_instruction"), None)
    instruction = run.claims[target.address] if target else None
    for evidence in finding.evidence:
        if evidence.role == "target_instruction":
            continue
        if evidence.role in {"previous_requirement", "effective_date"}:
            facts.add((evidence.doc_id, evidence.section_id, evidence.role, evidence.version, evidence.quote))
            continue
        claim = run.claims[evidence.address]
        if evidence.role == "different_parameter":
            facts.add((evidence.doc_id, evidence.section_id, evidence.role, claim.parameter))
        elif instruction and instruction.variant and instruction.variant in claim.excluded_variants:
            facts.add((evidence.doc_id, evidence.role, "excludes", instruction.variant))
        else:
            facts.add((evidence.doc_id, evidence.role, replace(claim, quote="")))
    return facts


def alerts(old: Run, new: Run) -> tuple[Alert, ...]:
    changes = []
    previous = {case.finding.case_id: case for case in old.results()}
    current = {case.finding.case_id: case for case in new.results()}
    aligned = align_cases({k: c.finding.requirement_id for k, c in previous.items()},
                          {k: c.finding.requirement_id for k, c in current.items()})
    grouped = {e.address for c in new.peer_cases for e in c.finding.evidence if e.role == "peer_instruction"}
    removed = previous.keys() - set(aligned.values())
    for case_id in sorted(removed | current.keys()):
        prior = previous.get(aligned.get(case_id, case_id))
        before = prior.finding if prior else None
        after = current[case_id].finding if case_id in current else None
        if after is None:
            if any(e.role == "target_instruction" and e.address in grouped for e in before.evidence):
                continue
            reason = "norm_comparison_removed" if before.rule_id in {"norm_limits", "norm_priority", "peer_instructions", "peer_bound"} else "instruction_removed"
        elif before is None:
            if after.verdict == "compatible" and not (after.expert_review and after.expert_review.required):
                continue
            reason = "new_finding"
        elif prior.decision_key() != current[case_id].decision_key():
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
