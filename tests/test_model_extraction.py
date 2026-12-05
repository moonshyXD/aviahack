import json
import os
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent.__main__ import snapshot
from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.deepseek import DeepSeek, ProviderError
from agent.model_extraction import ModelExtractor, configured_extractor
from agent.usecases import Analyzer
from service.analyze_worker import analyze


def answer(text):
    return {"status": "single", "object": "ротора", "action": "балансировка ротора",
            "limit": "верхний предел " + ("4" if "4 суток" in text else "3") + " суток",
            "anchor": "После приёмки заявки", "conditions": []}


@contextmanager
def mock_api(responder):
    received = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["Authorization"], body))
            code, result = responder(body)
            raw = json.dumps(result, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", received
        finally:
            server.shutdown()
            thread.join()


def completion(body):
    clause = json.loads(body["messages"][1]["content"])["clause"]
    return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer(clause))}}]}


class Stub:
    model = "test"
    def __init__(self, respond=answer):
        self.respond = respond

    def read(self, text, role, timeout):
        return self.respond(text)


class ModelExtractionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "docs"
        self.docs.mkdir()
        self.text = "После приёмки заявки балансировка ротора укладывается в верхний предел {} суток."
        (self.docs / "r.txt").write_text("Регламент R901\n1. " + self.text.format(3))
        self.target(4)
        self.k = read_knowledge(Path("docs/agent"))

    def target(self, n):
        (self.docs / "i.txt").write_text("Инструкция I901\nОснование: регламент R901\n1. " + self.text.format(n))

    def run_with(self, extractor, old=None):
        return Analyzer(self.k, extractor, ScopeSearch).analyze(snapshot(self.docs, "2026-12-05"), old)

    def test_itmai_uses_the_gateway_payload_and_rejects_other_hosts(self):
        env = {"DEEPSEEK_API_KEY": "test-key", "DEEPSEEK_BASE_URL": "https://ai.itmai.ru/v1",
               "DEEPSEEK_MODEL": "deepseek-v4.1-flash"}
        with patch.dict(os.environ, env):
            provider = configured_extractor("deepseek").provider
            with patch.object(provider._http, "open", side_effect=OSError) as send:
                with self.assertRaises(ProviderError):
                    provider.read(self.text.format(3), "general", 10)
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, "https://ai.itmai.ru/v1/chat/completions")
            payload = json.loads(request.data)
            self.assertEqual(payload["model"], env["DEEPSEEK_MODEL"])
            self.assertNotIn("thinking", payload)
            os.environ["DEEPSEEK_BASE_URL"] = "https://ai.itmai.ru.example.org/v1"
            with self.assertRaises(ValueError):
                configured_extractor("deepseek")

    def test_enters_through_http_and_worker_and_does_not_replace_core(self):
        with mock_api(completion) as (url, calls), patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key",
                    "DEEPSEEK_BASE_URL": url, "DEEPSEEK_MODEL": "deepseek-flash"}):
            self.assertEqual(self.run_with(GrammarExtractor()).findings()[0].verdict, "needs_expert")
            saved = self.root / "saved.json"
            report = analyze([str(self.docs), "2026-12-05", str(saved), "--mode", "deepseek"])
            card, = report["findings"]
            self.assertEqual(card["verdict"], "conflict")
            self.assertIn("4 сут.", card["reason"])
            self.assertIn("3 сут.", card["reason"])
            self.assertEqual(len(report["llm_extraction"]["verified"]), 2)
            self.assertEqual(len(calls), 2)
            for path, auth, payload in calls:
                self.assertEqual((path, auth, payload["model"]), ("/chat/completions", "Bearer test-key", "deepseek-flash"))
                self.assertEqual(payload["response_format"]["type"], "json_object")
                self.assertEqual(set(json.loads(payload["messages"][1]["content"])), {"role_in_document", "clause"})
                self.assertNotIn("tools", payload)
            self.target(3)
            edited = analyze([str(self.docs), "2026-12-05", str(self.root / "next.json"), "--mode", "deepseek", str(self.docs), "2026-12-05", str(saved)])
            self.assertEqual(edited["findings"][0]["verdict"], "compatible")
            self.assertEqual(edited["llm_extraction"]["calls"], 1)
            self.assertEqual(len(edited["llm_extraction"]["verified"]), 2)
            self.assertTrue(edited["alerts"])
            self.assertNotIn("test-key", json.dumps(report))

    def test_private_clause_never_leaves_process_or_consumes_provider_budget(self):
        secret = "sample.person@example.invalid"
        (self.docs / "i.txt").write_text("Инструкция I901\n1. " + self.text.format(4) + " Контакт: " + secret)
        with mock_api(completion) as (url, calls), patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "test-key", "DEEPSEEK_BASE_URL": url
        }):
            ex = configured_extractor("deepseek")
            self.run_with(ex)
            self.assertTrue(any(event["status"] == "privacy_withheld" for event in ex.events))
            self.assertEqual(len(calls), 1)
            self.assertEqual(ex.calls, 1)
            self.assertNotIn(secret, repr(calls))
            with self.assertRaisesRegex(ProviderError, "privacy_withheld"):
                ex.provider.read(self.text.format(4) + secret, "general", 2)
            self.assertEqual(len(calls), 1)

    def test_untrusted_or_unverifiable_spans_never_become_compatible(self):
        self.target(3)
        for changes in ({"limit": "верхний предел 30 суток"}, {"action": "покраска ротора"},
                        {"anchor": "После одобрения"}, {"object": "заявки"}, {"conditions": ["при дожде"]},
                        {"verdict": "compatible"}, {"status": "uncertain"}):
            with self.subTest(changes=changes):
                ex = ModelExtractor(Stub(lambda t: answer(t) | changes), "test")
                self.assertEqual(self.run_with(ex).findings()[0].verdict, "needs_expert")
                self.assertFalse(any(ev["status"] == "accepted" for ev in ex.events))

    def test_omitted_condition_second_clock_and_negation(self):
        for extra in (" только для исполнения Б", " либо 750 лётных часов", " кроме зимнего периода", "; проверка через 4 суток"):
            with self.subTest(extra=extra):
                (self.docs / "i.txt").write_text("Инструкция I901\nОснование: регламент R901\n1. "+self.text.format(3)[:-1]+extra+".")
                ex = ModelExtractor(Stub(), "test")
                self.assertEqual(self.run_with(ex).findings()[0].verdict, "needs_expert")
        (self.docs / "i.txt").write_text("Инструкция I901\nОснование: регламент R901\n1. "+self.text.format(3).replace("укладывается", "не укладывается"))
        self.assertEqual(self.run_with(ModelExtractor(Stub(), "test")).findings()[0].verdict, "needs_expert")

    def test_provider_failure_preserves_rules_and_retry_is_incremental(self):
        def fail(_):
            raise ProviderError("http_429")
        old = self.run_with(ModelExtractor(Stub(fail), "test"))
        self.assertEqual(old.findings()[0].verdict, "needs_expert")
        new = self.run_with(ModelExtractor(Stub(), "test"), old)
        self.assertEqual(new.findings()[0].verdict, "conflict")
        self.assertEqual(new.work.checked, 1)
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            self.assertIsInstance(configured_extractor(), GrammarExtractor)

    def test_english_condition_is_not_a_deadline_for_the_conditional_action(self):
        positive = "calibration of the sensor has an upper limit of 4 days after receipt."
        fields = dict(status="single", action="calibration of the sensor", object="sensor",
                      limit="an upper limit of 4 days", anchor="after receipt", conditions=[])
        (self.docs / "i.txt").write_text("Инструкция I901\nОснование: регламент R901\n1. " + positive)
        for text, expected in (
            (positive, "compatible"),
            ("an upper limit of 4 days after receipt is subject to calibration of the sensor.", "needs_expert"),
            ('"' + positive + '"', "needs_expert"),
            (positive.replace(" has ", ". has "), "needs_expert"),
        ):
            with self.subTest(text=text):
                (self.docs / "r.txt").write_text("Регламент R901\n1. " + text)
                run = self.run_with(ModelExtractor(Stub(lambda _: fields), "test"))
                self.assertEqual(run.findings()[0].verdict, expected)

    def test_uploaded_clauses_are_read_before_background_documents(self):
        (self.docs / "a.txt").write_text("Регламент A100\n1. " + self.text.format(3))
        ex = ModelExtractor(Stub(), "test")
        ex.max_calls = 2
        run = Analyzer(self.k, ex, ScopeSearch).analyze(
            snapshot(self.docs, "2026-12-05"), norm_files={"i.txt", "r.txt"})
        self.assertEqual(run.findings()[0].verdict, "conflict")
        self.assertEqual([e["document"] for e in ex.events if e["status"] == "accepted"], ["I901", "R901"])
        self.assertEqual(ex.events[-1]["status"], "budget_exhausted")

    def test_reconstruct_and_current_share_call_budget(self):
        with mock_api(completion) as (url, calls), patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "test-key", "DEEPSEEK_BASE_URL": url
        }), patch.object(ModelExtractor, "max_calls", 2):
            # Another date forces another extraction without a stored previous snapshot.
            args = [str(self.docs), "2026-12-05", str(self.root / "next.json"), "--mode", "deepseek",
                    str(self.docs), "2026-12-04", str(self.root / "missing.json")]
            report = analyze(args)
            self.assertEqual(len(calls), 2)
            self.assertEqual(report["llm_extraction"]["calls"], len(calls))
            local = analyze([str(self.docs), "2026-12-05", str(self.root / "local.json"), "--mode", "template"])
            self.assertEqual(local["analysis_mode"], "template")
            self.assertEqual(len(calls), 2)
            self.assertEqual(local["findings"][0]["verdict"], "needs_expert")

    def test_truncated_response_and_authentication_error(self):
        for code, result, why in [(200, {"choices":[{"finish_reason":"length","message":{"content":"{}"}}]}, "invalid_response"),
                                  (200, {"choices":[{"finish_reason":"stop","message":{"content":" "}}]}, "invalid_response"),
                                  (401, {"error":"secret text from upstream"}, "http_401")]:
            with self.subTest(code=code, why=why), mock_api(lambda _: (code, result)) as (url, _):
                with self.assertRaisesRegex(ProviderError, "^"+why+"$"):
                    DeepSeek("test-key", "deepseek-flash", url+"/chat/completions").read(self.text.format(3), "general", 2)
