import json
import tempfile
import unittest
from dataclasses import replace
from math import nextafter
from pathlib import Path

from agent.__main__ import snapshot
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.domain import Claim, Evidence, SourceFact, compare_interval
from agent.usecases import Analyzer, revise
from service.analyze_worker import load_run, save_run


ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE = read_knowledge(ROOT / "docs/agent")
POLICY = KNOWLEDGE.review_policy


class ReviewTests(unittest.TestCase):
    def test_six_categories_missing_evidence_and_threshold(self):
        for category, expected in (("units", .15), ("revision", .25), ("numeric", .40), ("dates", .45),
                                   ("terminology", .65), ("modality", .75)):
            with self.subTest(category=category):
                r = POLICY.assess(category, "conflict")
                self.assertEqual((r.score, r.required, bool(r.question)), (expected, expected >= POLICY.threshold, expected >= POLICY.threshold))
                matched = POLICY.assess(category, "compatible")
                self.assertEqual((matched.score, matched.required, matched.question), (0, False, None))
                r = POLICY.assess(category, "needs_expert")
                self.assertGreaterEqual(r.score, .70)
                self.assertTrue(r.required)
        boundary = replace(POLICY, base_scores={**POLICY.base_scores, "dates": POLICY.threshold})
        self.assertTrue(boundary.assess("dates", "conflict").required)
        self.assertFalse(replace(boundary, threshold=.61).assess("dates", "conflict").required)
        with self.assertRaises(ValueError):
            replace(POLICY, uncertainty_floor=POLICY.threshold / 2)

    def test_v3_threshold_uses_unrounded_score(self):
        self.assertEqual((POLICY.version, POLICY.threshold, POLICY.scale_max), ("expert-review-v3", .4575, .75))
        for value, required in ((nextafter(.4575, 0), False), (.4575, True), (nextafter(.4575, 1), True)):
            policy = replace(POLICY, base_scores={**POLICY.base_scores, "numeric": value})
            review = policy.assess("numeric", "conflict")
            self.assertEqual((review.score, review.required), (value, required))
            self.assertEqual((review.base_score, review.uncertainty_minimum), (value, 0))

    def test_words_and_permissions_make_it_to_expert(self):
        for param, actual, expected, score in (("term:осмотр", "обмер", "внешний осмотр", .65),
                                                ("modality:проверить", "may", "must_not", .75)):
            with self.subTest(parameter=param):
                def fact(doc, kind, value):
                    return SourceFact(Claim(kind, "кассета", parameter=param, amount=value),
                                      Evidence(doc, "1", "1.1", value, kind))
                result = compare_interval(fact("I", "instruction", actual), (fact("R", "general", expected),),
                                          (), (), POLICY)
                self.assertEqual(result.expert_review.score, score)
                self.assertTrue(result.expert_review.question)

    def test_compatible_decision_crosses_threshold_and_survives_cached_replay(self):
        engine = Analyzer(KNOWLEDGE, GrammarExtractor(), ScopeSearch)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "i.txt").write_text("Инструкция I55\n1. Объект Кассета. Интервал контроля составляет 24 месяца.")
            (root / "s.txt").write_text("Стандарт S55\n1. Объект Кассета. Интервал контроля составляет 24 месяца.")
            old = snapshot(root, "2026-04-01")
            (root / "r.txt").write_text("Регламент R55\n1. Объект Кассета. Интервал контроля составляет 12 месяцев.")
            new = snapshot(root, "2026-04-01")
            result = revise(engine, old, new)
            self.assertTrue(result.equivalent)
            event, = result.notifications
            self.assertEqual(event.before.verdict, event.after.verdict)
            self.assertEqual((event.before.expert_review.score, event.after.expert_review.score), (0, .70))
            self.assertEqual(event.after.expert_review.reason_code, "uncertain_authority")
            self.assertIn("R55", event.after.expert_review.question)
            self.assertIn("S55", event.after.expert_review.question)
            path = root / "state.json"
            save_run(result.incremental, path)
            cached = load_run(path)
            replay = engine.analyze(new, cached)
            self.assertEqual(replay.findings(), result.reference.findings())
            self.assertEqual(replay.work.checked, 0)
            context, rows = json.loads(path.read_text())
            context[-1] = "document-policy-v5"
            for row in rows:
                if row[3]:
                    row[3][0].pop("expert_review")
            path.write_text(json.dumps([context, rows]))
            self.assertEqual(engine.analyze(new, load_run(path)).findings(), replay.findings())
