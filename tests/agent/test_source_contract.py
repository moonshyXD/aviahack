import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from agent.adapters import GrammarExtractor, LocalSnapshot, ScopeSearch, read_knowledge
from agent.domain import Address
from agent.ports import Snapshot
from agent.usecases import Analyzer


class SourceContractTests(unittest.TestCase):
    def setUp(self):
        knowledge = read_knowledge(Path(__file__).resolve().parents[2] / "docs" / "agent")
        self.analyzer = Analyzer(knowledge, GrammarExtractor(), ScopeSearch)
        self.snapshot = LocalSnapshot({
            "analysis_date": "2026-03-01",
            "sections": [
                {"doc_id": "R", "version": "7", "section_id": "base",
                 "text": "Объект X. Интервал контроля: 12 месяцев."},
                {"doc_id": "I", "version": "5", "section_id": "check",
                 "text": "Объект X. Исполнение Б. Интервал контроля: 24 месяца. Основание: регламент R."},
            ],
        })
        self.provider = Mock(spec=Snapshot)
        self.provider.analysis_date = self.snapshot.analysis_date
        self.provider.manifest.return_value = self.snapshot.manifest()
        self.provider.read.side_effect = self.snapshot.read
        self.basis = self.snapshot.read(Address("R", "base"))

    def test_bad_manifest_is_rejected_before_first_read(self):
        basis = self.basis.entry
        invalid_entries = (
            (basis, "повторяется"),
            (replace(basis, version="8"), "повторяется"),
            (replace(basis, address=Address("R", "second"), version="8"), "несколько редакций"),
            (replace(basis, content_key=" "), "ключ содержимого"),
        )
        for extra, error in invalid_entries:
            with self.subTest(extra=extra):
                self.provider.manifest.return_value = (*self.snapshot.manifest(), extra)
                with self.assertRaisesRegex(ValueError, error):
                    self.analyzer.analyze(self.provider)
                self.provider.read.assert_not_called()

    def test_foreign_and_duplicate_hits_cannot_trigger_foreign_reads(self):
        foreign = Address("old", "base")
        search = Mock()
        search.search.return_value = (foreign, self.basis.entry.address, foreign)
        analyzer = Analyzer(self.analyzer.knowledge, GrammarExtractor(), lambda claims: search)
        run = analyzer.analyze(self.provider)
        finding, = run.findings()
        self.assertEqual((finding.rule_id, finding.recommended_months), ("general_interval", 12))
        self.assertEqual([e.doc_id for e in finding.evidence], ["I", "R"])
        self.assertNotIn(foreign, [call.args[0] for call in self.provider.read.call_args_list])

    def test_provider_failure_identifies_the_frozen_entry_and_preserves_cause(self):
        for error in (OSError("offline"), KeyError("missing")):
            with self.subTest(error=type(error)):
                def read(address):
                    if address == self.basis.entry.address:
                        raise error
                    return self.snapshot.read(address)

                self.provider.read.side_effect = read
                with self.assertRaisesRegex(ValueError, "R, пункт base, редакция 7") as caught:
                    self.analyzer.analyze(self.provider)
                self.assertIs(caught.exception.__cause__, error)

    def test_changed_text_cannot_validate_an_old_quote_under_the_same_key(self):
        prior = self.analyzer.analyze(self.snapshot)
        for previous in (None, prior):
            with self.subTest(reused=previous is not None):
                reads = 0

                def read(address):
                    nonlocal reads
                    if address == self.basis.entry.address:
                        reads += 1
                        if previous is not None or reads > 1:
                            return replace(self.basis, text=self.basis.text + " Пункт отменён.")
                    return self.snapshot.read(address)

                self.provider.read.side_effect = read
                with self.assertRaisesRegex(ValueError, "Текст изменился.*R, пункт base, редакция 7"):
                    self.analyzer.analyze(self.provider, previous)
