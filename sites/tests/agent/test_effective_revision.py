"""Calendar-boundary acceptance cases using a local full-replacement registry."""

import unittest
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from agent.adapters import GrammarExtractor, LocalSnapshot, ScopeSearch, read_knowledge
from agent.usecases import Analyzer, alerts

DEC_1 = date(2026, 12, 1)
DEC_4 = date(2026, 12, 4)
DEC_5 = date(2026, 12, 5)
DEC_6 = date(2026, 12, 6)


@dataclass(frozen=True)
class Edition:
    doc_id: str
    version: str
    effective: date
    section_id: str
    text: str


def registry_snapshot(editions, day):
    # The fixture contains full replacements of each document with distinct start dates.
    active = {}
    for edition in sorted(editions, key=lambda e: e.effective):
        if edition.effective <= day:
            active[edition.doc_id] = edition
    return LocalSnapshot({
        "analysis_date": day.isoformat(),
        "sections": [
            {"doc_id": e.doc_id, "version": e.version, "section_id": e.section_id, "text": e.text}
            for e in active.values()
        ],
    })


class EffectiveRevisionTests(unittest.TestCase):
    def setUp(self):
        knowledge = read_knowledge(Path(__file__).resolve().parents[2] / "docs" / "agent")
        self.analyzer = Analyzer(knowledge, GrammarExtractor(), ScopeSearch)
        self.general = Edition("R", "1", DEC_1, "r.2",
                               "Объект X. Интервал контроля: 12 месяцев. Исключения: приложение P.")
        self.instruction = Edition("I", "1", DEC_1, "i.7",
                                   "Объект X. Исполнение Б. Интервал контроля: 24 месяца. Основание: регламент R.")
        self.old = Edition("P", "1", DEC_1, "p.3", "Объект X. Для исполнения Б интервал контроля: 18 месяцев.")
        self.future = replace(self.old, version="2", effective=DEC_5, text=self.old.text.replace("18", "20"))
        self.editions = [self.general, self.instruction, self.old]

    def run_at(self, day, previous=None):
        snapshot = registry_snapshot(self.editions, day)
        run = self.analyzer.analyze(snapshot, previous)
        self.assertEqual(run.context_key[0], day.isoformat())
        self.assertEqual(run.findings(), self.analyzer.analyze(snapshot).findings())
        return run

    def assert_recommendation(self, run, months, basis):
        finding, = run.findings()
        self.assertEqual((finding.case_id, finding.verdict, finding.rule_id, finding.recommended_months),
                         ("i.7", "conflict", "explicit_exception", months))
        self.assertEqual([(e.doc_id, e.version, e.section_id, e.quote) for e in finding.evidence
                          if e.role == "exception"], [(basis.doc_id, basis.version, basis.section_id, basis.text)])

    def test_upload_has_no_effect_until_effective_date_then_replay_is_quiet(self):
        approved = self.run_at(DEC_4)
        self.assert_recommendation(approved, 18, self.old)
        self.editions.append(self.future)
        uploaded = self.run_at(DEC_4, approved)
        self.assert_recommendation(uploaded, 18, self.old)
        self.assertEqual(alerts(approved, uploaded), ())
        self.assertFalse(any(r.doc_id == "P" and r.version == "2" for r in uploaded.trace))

        effective = self.run_at(DEC_5, uploaded)
        self.assert_recommendation(effective, 20, self.future)
        change, = alerts(uploaded, effective)
        self.assertEqual((change.case_id, change.reason, change.before.recommended_months,
                          change.after.recommended_months), ("i.7", "decision_changed", 18, 20))
        self.assertEqual(alerts(effective, self.run_at(DEC_5, effective)), ())

    def test_retry_of_same_transition_in_mock_recipient_inbox(self):
        self.editions.append(self.future)
        before = self.run_at(DEC_4)
        after = self.run_at(DEC_5, before)
        deliveries = (alerts(before, after), alerts(before, after))
        self.assertEqual(len(deliveries[0]), 1)
        self.assertEqual(deliveries[0], deliveries[1])
        inbox = {}
        for delivery in deliveries:
            for event in delivery:
                key = ("editor-1", "run-dec4", "run-dec5", event.case_id, event.reason)
                inbox.setdefault(key, event)
        self.assertEqual(len(inbox), 1)
        self.assertEqual(next(iter(inbox.values())).case_id, "i.7")

    def test_corrected_instruction_resolves_case_and_preserves_previous_finding(self):
        self.editions.append(self.future)
        previous = self.run_at(DEC_5)
        corrected = replace(self.instruction, version="2", effective=DEC_6,
                            text=self.instruction.text.replace("24", "20"))
        self.editions.append(corrected)
        current = self.run_at(DEC_6, previous)
        change, = alerts(previous, current)
        self.assertEqual((change.case_id, change.before.verdict, change.after.verdict,
                          change.after.recommended_months), ("i.7", "conflict", "compatible", None))
        self.assertEqual([(e.version, e.quote) for e in change.after.evidence if e.role == "target_instruction"],
                         [("2", corrected.text)])
        self.assert_recommendation(previous, 20, self.future)

    def test_replacement_for_other_variant_withdraws_old_exception(self):
        self.editions.append(replace(self.future, text=self.future.text.replace("исполнения Б", "исполнения В")))
        before = self.run_at(DEC_4)
        after = self.run_at(DEC_5, before)
        change, = alerts(before, after)
        self.assertEqual((change.before.recommended_months, change.after.recommended_months,
                          change.after.rule_id), (18, 12, "general_interval"))
        self.assertEqual({e.doc_id for e in change.after.evidence}, {"I", "R"})

    def test_historical_replay_after_new_version_is_active(self):
        self.editions.append(self.future)
        active = self.run_at(DEC_5)
        self.editions.reverse()
        self.assert_recommendation(self.run_at(DEC_4, active), 18, self.old)
