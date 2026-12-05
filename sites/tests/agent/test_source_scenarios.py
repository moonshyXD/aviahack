import hashlib
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.domain import Address
from agent.ports import Entry, Section, Snapshot
from agent.usecases import Analyzer


DOCS = Path(__file__).resolve().parents[2] / "docs" / "agent"


def section(doc_id, version, section_id, text):
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Section(Entry(Address(doc_id, section_id), version, key), text)


INSTRUCTION = section(
    "OPS", "3", "check-B",
    "Объект Q. Исполнение Б. Интервал контроля: 24 месяца. Основание: регламент REG.",
)
NO_BASIS = section("OPS", "3", "check-B", "Объект Q. Исполнение Б. Интервал контроля: 24 месяца.")
GENERAL = section(
    "REG", "7", "interval",
    "Объект Q. Интервал контроля: 12 месяцев. Исключения: приложение ANN.",
)
EXCEPTION = section("ANN", "5", "limit-B", "Объект Q. Для исполнения Б интервал контроля: 18 месяцев.")
COPY = section("COPY", "9", "archived-limit", EXCEPTION.text)
UNLINKED_GENERAL = section("REG", "7", "interval", "Объект Q. Интервал контроля: 12 месяцев.")


class ReadOnlySnapshot:
    analysis_date = "2026-03-01"

    def __init__(self, *sections):
        self.sections = {s.entry.address: s for s in sections}

    def manifest(self):
        return tuple(s.entry for s in self.sections.values())

    def read(self, address):
        return self.sections[address]


def fixed_search(*addresses):
    search = Mock()
    search.search.return_value = addresses
    return lambda claims: search


class SourceScenarios(unittest.TestCase):
    def setUp(self):
        self.knowledge = read_knowledge(DOCS)
        self.analyzer = Analyzer(self.knowledge, GrammarExtractor(), ScopeSearch)

    def test_synthetic_sections_are_supported_by_the_current_grammar(self):
        for item, kind, variant, months, references in (
            (INSTRUCTION, "instruction", "Б", 24, ("REG",)),
            (NO_BASIS, "instruction", "Б", 24, ()),
            (GENERAL, "general", "", 12, ("ANN",)),
            (UNLINKED_GENERAL, "general", "", 12, ()),
            (EXCEPTION, "exception", "Б", 18, ()),
        ):
            with self.subTest(section=item.entry.address):
                claim = GrammarExtractor().extract(item, self.knowledge)
                self.assertEqual((claim.kind, claim.object_id, claim.variant, claim.months, claim.references),
                                 (kind, "Q", variant, months, references))

    def assert_exception_decision(self, run, decisive):
        finding, = run.findings()
        self.assertEqual((finding.case_id, finding.verdict, finding.rule_id, finding.recommended_months),
                         ("check-B", "conflict", "explicit_exception", 18))
        expected = {
            (s.entry.address.doc_id, s.entry.version, s.entry.address.section_id): (s.text, interval)
            for s, interval in ((INSTRUCTION, "24 месяца"), (GENERAL, "12 месяцев"), (decisive, "18 месяцев"))
        }
        quotes = {}
        for e in finding.evidence:
            quotes.setdefault((e.doc_id, e.version, e.section_id), []).append(e.quote)
        self.assertEqual(set(quotes), set(expected))
        reads = {(r.doc_id, r.version, r.section_id) for r in run.trace}
        self.assertTrue(set(quotes) <= reads)
        for address, (original, interval) in expected.items():
            for quote in quotes[address]:
                self.assertTrue(quote.strip())
                self.assertIn(quote, original)
            self.assertTrue(any(interval in quote for quote in quotes[address]), address)

    def test_search_returns_only_an_unrelated_identical_copy(self):
        snapshot = ReadOnlySnapshot(COPY, INSTRUCTION, GENERAL, EXCEPTION)
        analyzer = Analyzer(self.knowledge, GrammarExtractor(), fixed_search(COPY.entry.address))
        self.assert_exception_decision(analyzer.analyze(snapshot), EXCEPTION)

    def test_copy_cannot_replace_the_missing_explicit_appendix(self):
        finding, = self.analyzer.analyze(ReadOnlySnapshot(INSTRUCTION, GENERAL, COPY)).findings()
        self.assertEqual((finding.verdict, finding.rule_id, finding.recommended_months),
                         ("needs_expert", "missing_evidence", None))
        self.assertIn("ANN", finding.reason)
        self.assertFalse(any(e.doc_id == "ANN" for e in finding.evidence))

    def test_instruction_without_reference_cannot_borrow_a_matching_regulation(self):
        finding, = self.analyzer.analyze(ReadOnlySnapshot(NO_BASIS, GENERAL, EXCEPTION)).findings()
        self.assertEqual((finding.verdict, finding.rule_id, finding.recommended_months),
                         ("needs_expert", "missing_evidence", None))
        self.assertTrue(finding.reason.strip())

    def test_moved_section_has_its_new_address_even_when_old_text_still_exists_elsewhere(self):
        old = self.analyzer.analyze(ReadOnlySnapshot(INSTRUCTION, GENERAL, EXCEPTION, COPY))
        moved = section("ANN", "6", "chapter-4", EXCEPTION.text)
        current = self.analyzer.analyze(ReadOnlySnapshot(INSTRUCTION, GENERAL, moved, COPY), previous=old)
        self.assert_exception_decision(current, moved)

    def assert_source_problem(self, read, previous=None):
        clean = ReadOnlySnapshot(INSTRUCTION, GENERAL, EXCEPTION, COPY)
        provider = Mock(spec=Snapshot)
        provider.analysis_date = clean.analysis_date
        provider.manifest.return_value = clean.manifest()

        def read_section(address):
            if address == EXCEPTION.entry.address:
                return read()
            return clean.read(address)

        provider.read.side_effect = read_section
        try:
            run = self.analyzer.analyze(provider, previous=previous)
        except Exception as error:
            diagnostic = str(error)
        else:
            finding, = run.findings()
            self.assertEqual((finding.verdict, finding.rule_id, finding.recommended_months),
                             ("needs_expert", "missing_evidence", None))
            self.assertFalse(any(e.doc_id in ("ANN", "COPY") for e in finding.evidence))
            diagnostic = finding.reason
        self.assertIn("limit-B", diagnostic, "Диагностика должна указывать недоступный пункт.")

    def test_read_returns_another_document_with_the_exact_same_text(self):
        self.assert_source_problem(lambda: COPY)

    def test_manifest_advertises_one_version_and_read_returns_another(self):
        changed = replace(EXCEPTION, entry=replace(EXCEPTION.entry, version="6"))
        self.assert_source_problem(lambda: changed)

    def test_reused_evidence_is_checked_against_the_current_source(self):
        old = self.analyzer.analyze(ReadOnlySnapshot(INSTRUCTION, GENERAL, EXCEPTION, COPY))
        changed = replace(EXCEPTION, entry=replace(EXCEPTION.entry, version="6"))
        self.assert_source_problem(lambda: changed, previous=old)

    def test_unavailable_section_is_identified_even_if_the_provider_omits_its_address(self):
        def unavailable():
            raise OSError("Чтение временно недоступно")

        self.assert_source_problem(unavailable)

    def test_search_miss_cannot_hide_an_exception_with_unresolved_priority(self):
        snapshot = ReadOnlySnapshot(INSTRUCTION, UNLINKED_GENERAL, EXCEPTION)
        analyzer = Analyzer(self.knowledge, GrammarExtractor(), fixed_search())
        try:
            run = analyzer.analyze(snapshot)
        except Exception as error:
            self.assertRegex(str(error).lower(), r"поиск|кандидат|неполн|search|candidate|incomplete|ann")
            return
        finding, = run.findings()
        self.assertEqual((finding.verdict, finding.rule_id, finding.recommended_months),
                         ("needs_expert", "missing_evidence", None))
        self.assertTrue(finding.reason.strip())

    def test_foreign_search_address_cannot_be_used_as_evidence(self):
        foreign = Address("OLD-INDEX", "obsolete")
        analyzer = Analyzer(self.knowledge, GrammarExtractor(), fixed_search(foreign))
        try:
            run = analyzer.analyze(ReadOnlySnapshot(INSTRUCTION, GENERAL, EXCEPTION))
        except Exception as error:
            self.assertIn("OLD-INDEX", str(error))
            return
        finding, = run.findings()
        if finding.verdict == "needs_expert":
            self.assertEqual((finding.rule_id, finding.recommended_months), ("missing_evidence", None))
            self.assertTrue(finding.reason.strip())
            self.assertFalse(any(e.doc_id == "OLD-INDEX" for e in finding.evidence))
        else:
            self.assert_exception_decision(run, EXCEPTION)
