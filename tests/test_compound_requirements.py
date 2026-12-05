import tempfile
import unittest
from pathlib import Path

from agent.__main__ import snapshot
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.usecases import Analyzer, alerts
from service.analyze_worker import load_run, save_run


ROOT = Path(__file__).resolve().parents[1]
STORE = "Журнал хранят 8 месяцев."
CHECK = "Между проверками журнала должно пройти не более 2 месяцев."


class CompoundRequirementsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.engine = Analyzer(read_knowledge(ROOT / "docs/agent"), GrammarExtractor(), ScopeSearch)

    def analyze(self, norm, target="Проверяйте журнал каждые 3 месяца.", previous=None):
        (self.folder / "reg.txt").write_text("Регламент R71\nОбъект: кассета\n1.4. " + norm)
        (self.folder / "instr.txt").write_text(
            "Инструкция I36\nОбъект: кассета\nОснование: регламент R71\n2.3. " + target)
        return self.engine.analyze(snapshot(self.folder, "2026-10-01"), previous)

    def test_limit_with_exact_quote_and_boundary(self):
        for norm in (STORE + " " + CHECK, CHECK + " " + STORE, STORE + "\n" + CHECK):
            for months, verdict in ((3, "conflict"), (2, "compatible")):
                target = f"Проверяйте журнал каждые {months} месяца."
                result, = self.analyze(norm, target).findings()
                self.assertEqual((result.case_id, result.verdict), ("I36/2.3", verdict))
                self.assertEqual([(e.source_file, e.section_id, e.quote) for e in result.evidence],
                                 [("instr.txt", "2.3", target), ("reg.txt", "1.4", CHECK)])

    def test_interval_paraphrases_preserve_verdict_and_verbatim_evidence(self):
        templates = (
            "Проверяйте журнал каждые {n} месяца.",
            "Журнал проверяйте с интервалом ровно в {word} месяца.",
            "После каждой проверки журнала следующую проводите ровно через {word} месяца.",
            "Журнал подлежит обязательной проверке. Интервал между двумя последовательными проверками составляет ровно {word} месяца.",
            "Периодичность проведения проверки журнала составляет один раз в {word} месяца.",
            "Дата следующей проверки журнала наступает ровно через {word} месяца после предыдущей.",
            "Проводите проверку журнала с {adjective} интервалом.",
        )
        for n, word, adjective, verdict in ((2, "два", "двухмесячным", "compatible"),
                                            (3, "три", "трёхмесячным", "conflict")):
            for template in templates:
                target = template.format(n=n, word=word, adjective=adjective)
                with self.subTest(target=target):
                    result, = self.analyze(CHECK, target).findings()
                    self.assertEqual(result.verdict, verdict)
                    self.assertEqual([(e.source_file, e.section_id, e.quote) for e in result.evidence],
                                     [("instr.txt", "2.3", target), ("reg.txt", "1.4", CHECK)])

    def test_adjectives_retain_the_parameter_and_bound(self):
        norm = "Максимальный межпроверочный интервал — трехмесячный."
        result, = self.analyze(norm, "Проверяйте журнал каждые 2 месяца.").findings()
        self.assertEqual(result.verdict, "compatible")
        storage = "Установлен двухмесячный срок хранения журнала."
        self.assertEqual(self.analyze(storage, "Храните журнал 2 месяца.").findings()[0].verdict, "compatible")
        self.assertEqual(self.analyze(storage).findings()[0].verdict, "needs_expert")
        for target in ("Проверяйте двухмесячный журнал.", "Проверяйте журнал с двух- или трёхмесячным интервалом.",
                       "Проверяйте журнал с двух- и трёхмесячным интервалом."):
            with self.subTest(target=target):
                self.assertEqual(self.analyze(CHECK, target).findings()[0].verdict, "needs_expert")

    def test_interval_detail_preserves_other_requirements_and_revision_identity(self):
        intro = "Журнал подлежит обязательной проверке."
        detail = "Интервал между проверками составляет два месяца."
        norm = STORE + " " + CHECK
        initial = self.analyze(norm, STORE + " " + intro + "\n" + detail)
        revised = self.analyze(norm, STORE + " " + intro + "\n" + detail.replace("два", "три"), initial)
        self.assertEqual(sorted(f.verdict for f in initial.findings()), ["compatible", "compatible"])
        change, = alerts(initial, revised)
        self.assertEqual(change.after.verdict, "conflict")
        self.assertEqual(change.before.requirement_id, change.after.requirement_id)
        self.assertEqual(change.after.evidence[0].quote, intro + "\n" + detail.replace("два", "три"))
        self.assertEqual((revised.work.checked, revised.work.reused_findings), (1, 1))
        combined = intro + " Интервал между проверками — трёхмесячный."
        result, = self.analyze(CHECK, combined).findings()
        self.assertEqual((result.verdict, result.evidence[0].quote), ("conflict", combined))
        for other in ("Интервал между проверками насоса составляет три месяца.",
                      "Интервал между проверками составляет три месяца, если крышка закрыта."):
            with self.subTest(other=other):
                items = self.analyze(norm, intro + " " + other).findings()
                self.assertEqual({item.evidence[0].quote for item in items}, {intro, other})

    def test_question_identifies_missing_operation_or_variant(self):
        result, = self.analyze(STORE).findings()
        self.assertEqual(result.verdict, "needs_expert")
        self.assertRegex(result.expert_review.question, "проверк")
        self.assertIn(STORE, [e.quote for e in result.evidence])
        conditional = STORE + " Для исполнения Б журнал проверяют каждые 2 месяца."
        result, = self.analyze(conditional).findings()
        self.assertTrue(result.expert_review.required)
        self.assertIn("Б", result.expert_review.question.upper())

    def test_storage_change_preserves_inspection_and_reuses_card(self):
        original = self.analyze(STORE + " " + CHECK)
        cache = self.folder / "checkpoint.json"
        save_run(original, cache)
        cached = load_run(cache)
        norm = STORE.replace("8", "10") + " " + CHECK
        revised = self.analyze(norm, previous=cached)
        self.assertEqual(self.analyze(norm).findings(), revised.findings())
        self.assertFalse(alerts(cached, revised))
        self.assertEqual((revised.work.checked, revised.work.reused_findings), (0, 1))

    def test_condition_on_either_side_and_unknown_second_inspection_rule(self):
        target = "Проверяйте журнал каждые 2 месяца."
        for condition in ("Если крышка закрыта, журнал проверяют каждые 3 месяца.",
                          "Журнал проверяют каждые 3 месяца, если крышка закрыта."):
            result, = self.analyze(CHECK + " " + condition, target).findings()
            self.assertTrue(result.expert_review.required)
            self.assertIn("крышка закрыта", result.expert_review.question)
        unresolved = "Интервал проверки журнала для этой партии уточняется по таблице."
        result, = self.analyze(CHECK + " " + unresolved, target).findings()
        self.assertEqual(result.verdict, "needs_expert")
        self.assertIn(unresolved, [e.quote for e in result.evidence])

    def test_unresolved_storage_does_not_hide_inspection_limit(self):
        unknown = "Срок хранения журнала устанавливают по отдельной ведомости."
        result, = self.analyze(unknown + " " + CHECK).findings()
        self.assertEqual(result.verdict, "conflict")
        self.assertIn(CHECK, [e.quote for e in result.evidence])
        self.assertNotIn(unknown, [e.quote for e in result.evidence])

    def test_multiple_instruction_requirements_keep_source_location(self):
        target = "Журнал хранят 8 месяцев. Проверяйте журнал каждые 3 месяца."
        original = self.analyze(STORE + " " + CHECK, target)
        findings = original.findings()
        self.assertCountEqual([f.verdict for f in findings], ["compatible", "conflict"])
        self.assertEqual(len({f.case_id for f in findings}), 2)
        for finding in findings:
            target_quote, source_quote = finding.evidence
            self.assertIn(target_quote.quote, target)
            self.assertEqual((target_quote.source_file, target_quote.section_id), ("instr.txt", "2.3"))
            self.assertEqual((source_quote.source_file, source_quote.section_id), ("reg.txt", "1.4"))
        reversed_target = "Проверяйте журнал каждые 3 месяца. Журнал хранят 8 месяцев."
        revised = self.analyze(CHECK + " " + STORE, reversed_target, original)
        self.assertEqual({f.case_id: f.verdict for f in findings},
                         {f.case_id: f.verdict for f in revised.findings()})
        self.assertFalse(alerts(original, revised))

    def test_expanding_a_single_instruction_keeps_its_identity(self):
        instruction = "Проверяйте журнал каждые 3 месяца."
        original = self.analyze(STORE + " " + CHECK, instruction)
        compound = self.analyze(STORE + " " + CHECK, STORE + " " + instruction, original)
        single, = original.findings()
        conflict, = [f for f in compound.findings() if f.verdict == "conflict"]
        self.assertEqual(single.requirement_id, conflict.requirement_id)
        self.assertFalse(alerts(original, compound))
        self.assertEqual(self.analyze(STORE + " " + CHECK, STORE + " " + instruction).findings(),
                         compound.findings())

    def test_two_operations_change_independently_across_cached_editions(self):
        target = STORE + " Проверяйте журнал каждые 2 месяца."
        initial = self.analyze(STORE + " " + CHECK, target)
        cache = self.folder / "checkpoint.json"
        save_run(initial, cache)
        norm = STORE.replace("8", "10") + " " + CHECK
        updated = self.analyze(norm, target, load_run(cache))
        self.assertEqual((updated.work.checked, updated.work.reused_findings), (1, 1))
        self.assertEqual(self.analyze(norm, target).findings(), updated.findings())
        change, = alerts(initial, updated)
        self.assertEqual(change.after.evidence[0].quote, STORE)
        (self.folder / "reg.txt").write_text("Регламент R71\nОбъект: кассета\nРедакция 2\n1.4. " +
                                            norm.replace("более 2 месяцев", "более 1 месяца"))
        tightened = self.engine.analyze(snapshot(self.folder, "2026-10-01"), updated)
        change, = alerts(updated, tightened)
        self.assertEqual(change.after.evidence[0].quote, "Проверяйте журнал каждые 2 месяца.")
        self.assertEqual((tightened.work.checked, tightened.work.reused_findings), (1, 1))
        self.assertEqual({e.version for f in tightened.findings() for e in f.evidence if e.doc_id == "R71"}, {"2"})

    def test_reorder_variants_and_keep_shared_scope(self):
        targets = ["Для исполнения А журнал проверяют каждые 2 месяца.",
                   "Для исполнения Б журнал проверяют каждые 3 месяца."]
        first = self.analyze(CHECK, " ".join(targets))
        second = self.analyze(CHECK, " ".join(reversed(targets)), first)
        self.assertEqual(first.findings(), second.findings())
        self.assertFalse(alerts(first, second))
        scoped = "Для исполнения Б: " + STORE + " " + CHECK
        results = self.analyze(scoped, STORE + " Проверяйте журнал каждые 2 месяца.").findings()
        self.assertEqual(len(results), 2)
        for finding in results:
            self.assertTrue(finding.expert_review.required)
            self.assertIn("Б", finding.expert_review.question.upper())
            self.assertIn("Для исполнения Б:", [e.scope_quote for e in finding.evidence])

    def test_shared_precondition_and_independent_part_identity(self):
        norm = "При закрытой крышке журнал хранят 8 месяцев и проверяют каждые 2 месяца."
        for target in (STORE, "Проверяйте журнал каждые 2 месяца."):
            result, = self.analyze(norm, target).findings()
            self.assertEqual(result.verdict, "needs_expert")
            self.assertIn("крышке", result.expert_review.question)
            self.assertTrue(any("крышке" in e.scope_quote for e in result.evidence))
        norm = "Длина вала 8 мм. Длина оси 3 мм."
        first = self.analyze(norm, "Длина вала 10 мм.")
        second = self.analyze(norm, "Длина оси 3 мм. Длина вала 10 мм.", first)
        original, = first.findings()
        surviving, = [f for f in second.findings() if f.verdict == "conflict"]
        self.assertEqual(original.requirement_id, surviving.requirement_id)
        self.assertFalse(alerts(first, second))

    def test_local_condition_does_not_replace_shared_condition(self):
        norm = ("Если крышка закрыта: Журнал хранят 8 месяцев. "
                "Если индикатор горит, журнал проверяют каждые 2 месяца.")
        finding, = self.analyze(norm, "Если индикатор горит, проверяйте журнал каждые 2 месяца.").findings()
        self.assertEqual(finding.verdict, "needs_expert")
        self.assertIn("крышка закрыта", finding.expert_review.question)

    def test_numeric_edit_under_shared_condition_keeps_instruction_identity(self):
        target = "Если крышка закрыта: Журнал хранят 8 месяцев. Проверяйте журнал каждые 2 месяца."
        original = self.analyze(STORE + " " + CHECK, target)
        revised = self.analyze(STORE + " " + CHECK, target.replace("2 месяца", "3 месяца"), original)
        event, = alerts(original, revised)
        self.assertEqual(event.reason, "decision_changed")
        self.assertEqual(event.before.requirement_id, event.after.requirement_id)
