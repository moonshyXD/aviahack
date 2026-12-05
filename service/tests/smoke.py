"""Run HTTP acceptance checks in a newly created, private Compose project."""

import base64
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def file(name, text):
    return {"name": name, "content_base64": base64.b64encode(text.encode()).decode()}


def rule(months, version):
    return file("регламент.txt", f"Регламент R\nВерсия: {version}\n1. Объект Вал. Интервал контроля: {months} месяцев.")


def target():
    return file("инструкция.txt", "Инструкция I\nВерсия: 1\n2. Объект Вал. Исполнение Б. "
                "Интервал контроля: 12 месяцев. Основание: регламент R.")


class HTTP:
    def __init__(self, base):
        self.base = base

    def request(self, method, path, body=None, expected=200, raw=False, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
        try:
            resp = urlopen(req, timeout=110)
        except HTTPError as error:
            resp = error
        with resp:
            payload = resp.read()
            acceptable = (expected,) if isinstance(expected, int) else expected
            assert resp.status in acceptable, (method, path, resp.status, payload.decode()[:600])
            if resp.status >= 400:
                assert resp.headers.get_content_type() == "application/problem+json"
            if resp.status == 201:
                assert resp.headers["Location"] == "/api/runs/" + json.loads(payload)["run_id"]
            return payload if raw else json.loads(payload)

    def get(self, path):
        return self.request("GET", path)


def wait_ready(check):
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except (URLError, OSError, subprocess.CalledProcessError):
            pass
        time.sleep(1)
    raise RuntimeError("Сервис не ответил вовремя.")


@contextmanager
def stack():
    name = "trout-smoke-" + uuid4().hex[:12]
    with TemporaryDirectory() as placeholder:
        web = ROOT / "web"
        if not (web / "index.html").exists():
            web = Path(placeholder)
            web.chmod(0o755)
            (web / "index.html").write_text("<html>Smoke</html>")
        # Smoke fixtures exercise the local rules inside the DeepSeek pipeline.
        settings = Path(placeholder) / "smoke.env"
        settings.write_text("DEEPSEEK_API_KEY=smoke-fixture\nDEEPSEEK_BASE_URL=http://127.0.0.1:9/v1\n")
        env = dict(os.environ, TROUT_PORT="0", TROUT_WEB_DIR=str(web), LUMO_LLM_ENV_FILE=str(settings))
        env.setdefault("COMPOSE_FILE", "compose.yaml")
        def compose(*args, capture=False):
            return subprocess.run(["docker", "compose", "-p", name, *args], cwd=ROOT, env=env,
                                  check=True, text=True, capture_output=capture).stdout
        try:
            compose("up", "-d", "--build")
            addr = compose("port", "api", "8080", capture=True).strip()
            http = HTTP("http://" + addr)
            wait_ready(lambda: http.get("/api/sets") == {"items": []})
            assert http.request("GET", "/", raw=True) == (web / "index.html").read_bytes()
            yield http, compose
        finally:
            compose("down", "-v", "--rmi", "local")


def verify_candidates(run_id):
    from agent.__main__ import snapshot
    from agent.domain import Address, Claim
    from service.candidates import IndexedCandidates
    from service.elastic import Elasticsearch
    from service.repository import Postgres
    from uuid import UUID

    registry = Postgres(os.environ["DATABASE_URL"])
    key = UUID(run_id)
    with TemporaryDirectory() as sources:
        folder = Path(sources)
        for f in registry.sources(key):
            (folder / f.name).write_bytes(f.data)
        from service.search_snapshots import active_index
        index_id = active_index(registry, registry.run(key)["report"].get("retrieval", {}), key)
        port = IndexedCandidates(Elasticsearch(os.environ["ELASTICSEARCH_URL"]), index_id,
                                 snapshot(folder, registry.run(key)["analysis_date"].isoformat()))
        assert Address("R", "1") in port.search(Claim("instruction", object_id="Вал", quote="Интервал контроля"))


def check_upload_limit(base):
    limit = 24 * 1024**2
    address = urlsplit(base).netloc
    for chunked in (False, True):
        conn = HTTPConnection(address, timeout=15)
        try:
            if chunked:
                block = b" " * (256 * 1024)
                chunks = iter([block] * (limit // len(block)) + [b"x"])
                conn.request("POST", "/api/sets", body=chunks, headers={"Content-Type": "application/json"},
                             encode_chunked=True)
            else:
                conn.putrequest("POST", "/api/sets")
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(limit + 1))
                conn.putheader("Expect", "100-continue")
                conn.endheaders()
            with conn.getresponse() as response:
                assert response.status == 413 and json.load(response)["status"] == 413
        finally:
            conn.close()


def http_contract(http, run_path):
    assert http.get("/api/analysis-modes") == {"deepseek": True}
    for path in ("/api/corpus/current", "/api/sets", f"/api/sets/{uuid4()}/revision-preview", f"/api/sets/{uuid4()}/revisions"):
        method = "GET" if path == "/api/corpus/current" else "POST"
        error = http.request(method, path, None if method == "GET" else {}, expected=422,
                             headers={"X-Analysis-Mode": "template"})
        assert "DeepSeek" in error["detail"]
    endpoint = http.base + "/api/sets"
    for content, media, status in ((b"{", "application/json", 400), (b"{}", "text/plain", 415),
                                   (b"{}", "application/vnd.test+json", 422)):
        try:
            urlopen(Request(endpoint, data=content, headers={"Content-Type": media}), timeout=10)
        except HTTPError as exc:
            with exc:
                assert exc.code == status and exc.headers.get_content_type() == "application/problem+json"
                error = json.load(exc)
                assert error["type"] == "about:blank" and error["status"] == status and error["detail"]
        else:
            raise AssertionError(f"Ожидался HTTP {status}")
    with urlopen(Request(endpoint, method="OPTIONS"), timeout=10) as response:
        assert set(response.headers["Allow"].split(", ")) == {"GET", "HEAD", "OPTIONS", "POST"}
    with urlopen(Request(endpoint, method="HEAD"), timeout=10) as response:
        assert response.status == 200 and not response.read()
    path = http.base + run_path + "/files/" + quote("регламент.txt")
    with urlopen(Request(path, headers={"Range": "bytes=1-4"}), timeout=10) as response:
        expected = base64.b64decode(rule(12, 1)["content_base64"])
        assert response.status == 206 and response.read() == expected[1:5]
        assert response.headers["Content-Range"] == f"bytes 1-4/{len(expected)}"
        assert quote("регламент.txt") in response.headers["Content-Disposition"]
    http.request("GET", "/api/runs/invalid-uuid", expected=404)
    http.request("GET", run_path.replace("-", ""), expected=404)
    http.request("PATCH", "/api/sets", expected=405)
    check_upload_limit(http.base)


def check_exports(http, run_path):
    class VisibleText(HTMLParser):
        def __init__(self):
            super().__init__()
            self.text = []

        def handle_data(self, data):
            self.text.append(data)

    saved = http.get(run_path)
    payload = http.get(run_path + "/export/json")
    assert set(payload) == {"findings"}
    assert len(payload["findings"]) == len(saved["report"]["findings"])
    assert all(row["quote_a"] in [e["quote"] for f in saved["report"]["findings"] for e in f["evidence"]] for row in payload["findings"])
    page = VisibleText()
    page.feed(http.request("GET", run_path + "/export/html", raw=True).decode())
    with ZipFile(BytesIO(http.request("GET", run_path + "/export/docx", raw=True))) as doc:
        assert doc.testzip() is None
        xml = ElementTree.fromstring(doc.read("word/document.xml"))
        word = [t.text for t in xml.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")]
    for finding in saved["report"]["findings"]:
        for value in (finding["reason"], *(e["quote"] for e in finding["evidence"])):
            assert value in page.text and value in word
    for fmt in ("json", "html", "docx"):
        with urlopen(Request(http.base + run_path + "/export/" + fmt, method="HEAD"), timeout=15) as response:
            assert response.headers["Content-Disposition"] == f'attachment; filename="aviahack-{saved["run_id"]}.{fmt}"'
    http.request("GET", run_path + "/export/xlsx", expected=404)


def real_demo(http, compose):
    def es_ready():
        return compose("exec", "-T", "search", "curl", "-fsS",
                       "http://localhost:9200/_cluster/health", capture=True)
    def counts():
        return compose("exec", "-T", "db", "psql", "-U", "registry", "-Atc",
                       "SELECT (SELECT count(*) FROM runs),(SELECT count(*) FROM originals),"
                       "(SELECT count(*) FROM alerts),(SELECT count(*) FROM run_files)", capture=True).strip()

    wait_ready(es_ready)
    request = dict(operation_id=str(uuid4()), name="Контроль", analysis_date="2026-01-02",
                   files=[target(), rule(12, 1)])
    init = http.request("POST", "/api/sets", request, 201)
    run1 = "/api/runs/" + init["run_id"]
    http_contract(http, run1)
    assert init["index_status"] == "ready", init
    assert http.get(run1 + "/cards")["items"][0]["after"]["verdict"] == "compatible"
    query = "/search?" + urlencode({"q": "контроль"})
    hits = http.get(run1 + query)["items"]
    assert any(h["source_file"] == "регламент.txt" and h["section_id"] == "1" for h in hits), hits
    compose("exec", "-T", "api", "python", "-c",
            "import sys; from service.tests.smoke import verify_candidates; verify_candidates(sys.argv[1])",
            init["run_id"])
    registry = http.get(run1 + "/files")["items"]
    assert any(f["doc_id"] == "R" and f["version"] == "1" for f in registry), registry
    assert counts() == "1|2|0|2"
    assert http.get("/api/alerts") == {"items": [], "unread_count": 0}
    assert http.request("POST", "/api/sets", request)["run_id"] == init["run_id"]
    http.request("POST", "/api/sets", dict(request, name="Другое имя"), 409)
    http.request("POST", "/api/sets", dict(request, files=[file("../other.txt", "x")]), 422)
    base_path = "/api/sets/" + init["set_id"]
    change = dict(base_run_id=init["run_id"], analysis_date="2026-02-02", replace_name="регламент.txt",
                  file=rule(18, 2))
    preview = http.request("POST", base_path + "/revision-preview", change)
    assert len(preview["cards"]) == 1, preview
    event = preview["cards"][0]
    assert event["before"]["verdict"] == "compatible" and event["after"]["verdict"] == "conflict", event
    assert counts() == "1|2|0|2"
    change["operation_id"] = str(uuid4())

    compose("stop", "search")
    def submit():
        return http.request("POST", base_path + "/revisions", change, (200, 201))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, replay = list(pool.map(lambda _: submit(), range(2)))
    assert first["run_id"] == replay["run_id"] and counts() == "2|3|1|4"
    assert all(result["index_status"] == "pending" and result["index_error"] for result in (first, replay))
    run2 = "/api/runs/" + first["run_id"]
    http.request("GET", run2 + query, expected=503)
    original_path = "/files/" + quote(change["replace_name"])
    assert http.request("GET", run2 + original_path, raw=True) == base64.b64decode(change["file"]["content_base64"])
    assert http.request("GET", run1 + original_path, raw=True) == base64.b64decode(rule(12, 1)["content_base64"])
    http.request("POST", base_path + "/revisions", dict(change, operation_id=str(uuid4())), 409)

    compose("start", "search")
    wait_ready(es_ready)
    assert http.request("POST", run2 + "/sync")["index_status"] == "ready"
    assert http.request("POST", run2 + "/sync")["index_status"] == "ready"
    assert any(h["version"] == "2" and "18" in h["text"] for h in http.get(run2 + query)["items"])
    binding = http.get(run2)["report"]["retrieval"]
    physical = binding["index_id"]
    if "snapshot_key" in binding:
        fingerprint = binding["snapshot_key"]
        assert len(fingerprint) == 64 and all(c in "0123456789abcdef" for c in fingerprint)
        physical = compose("exec", "-T", "db", "psql", "-U", "registry", "-Atc",
                           f"SELECT index_id FROM search_snapshots WHERE fingerprint='{fingerprint}' AND ready",
                           capture=True).strip()
    compose("exec", "-T", "search", "curl", "-fsS", "-X", "DELETE",
            "http://localhost:9200/trout-" + physical, capture=True)
    http.request("GET", run2 + query, expected=503)
    assert http.request("POST", run2 + "/sync")["index_status"] == "ready"
    assert len(http.get(run2 + query)["items"]) == 2
    alerts = http.get("/api/alerts")
    assert alerts["unread_count"] == 1 and len(alerts["items"]) == 1
    alert = alerts["items"][0]
    assert alert["run_id"] == first["run_id"] and alert["source_file"] == "инструкция.txt", alert
    http.request("GET", run2 + "/cards/absent", expected=404)
    assert http.get("/api/alerts")["unread_count"] == 1
    path = run2 + "/cards/" + quote(alert["case_id"], safe="")
    card = http.get(path)
    check_exports(http, run1)
    check_exports(http, run2)
    assert card["after"] == event["after"] and card["before"] == event["before"]
    assert any(e["version"] == "2" and "18" in e["quote"] for e in card["after"]["evidence"])
    read = "/api/alerts/" + alert["id"] + "/read"
    assert http.request("PUT", read)["read_at"] == http.request("PUT", read)["read_at"]
    compose("restart", "api")
    http.base = "http://" + compose("port", "api", "8080", capture=True).strip()
    wait_ready(lambda: http.get("/api/alerts")["unread_count"] == 0)
    assert http.get(path) == card
    work = http.get(run2)["report"]["work"]
    assert work["previous_run_reused"] is True and work["reused_extractions"] > 0
    assert counts() == "2|3|1|4"
    removed = dict(operation_id=str(uuid4()), base_run_id=first["run_id"], analysis_date="2026-03-02",
                   replace_name="инструкция.txt", file=file("памятка.txt", "Справка.\n7. Перечень деталей."))
    third = http.request("POST", base_path + "/revisions", removed, 201)
    removed_card = http.get("/api/runs/" + third["run_id"] + "/cards/" + quote(alert["case_id"], safe=""))
    assert removed_card["after"] is None and removed_card["before"] == card["after"]
    assert third["coverage"]["empty_reason"] and http.get(path) == card
    incomplete = dict(request, operation_id=str(uuid4()), files=[*request["files"], file("ошибка.docx", "повреждено")])
    partial = http.request("POST", "/api/sets", incomplete, 201)
    assert partial["warnings"] and partial["coverage"]["total_sections"] >= 2
    partial_files = http.get("/api/runs/" + partial["run_id"] + "/files")["items"]
    assert any(f["name"] == "ошибка.docx" and f["version"] is None for f in partial_files)
    print("PASS: реестр, CLI, preview, реальный поиск, сбой и восстановление ES, повтор, карточка и прочтение.")
    user_dataset_scope(http, counts)


def user_dataset_scope(http, counts):
    examples = ROOT / "agent/examples/two-regulations"
    intervals = {"R71.txt": "12 месяцев", "R72.txt": "24 месяца"}
    originals = {name: (examples / name).read_bytes() for name in intervals}
    files = [dict(name=name, content_base64=base64.b64encode(data).decode()) for name, data in originals.items()]
    digests = {name: sha256(data).hexdigest() for name, data in originals.items()}
    for scope in ({"include_corpus": False}, {}):
        request = dict(operation_id=str(uuid4()), name="Два регламента", analysis_date="2026-10-19",
                       files=files, **scope)
        created = http.request("POST", "/api/sets", request, 201)
        run_path = "/api/runs/" + created["run_id"]
        saved = http.get(run_path)
        assert saved["run_id"] == created["run_id"]
        report = saved["report"]
        assert "comparison" not in report, (scope, report.get("comparison"))
        assert saved["analysis_date"] == report["context"]["analysis_date"] == request["analysis_date"]
        finding, = report["findings"]
        assert finding["verdict"] == "conflict", finding
        evidence = finding["evidence"]
        assert len(evidence) == 2 and {e["source_file"] for e in evidence} == originals.keys(), evidence
        for item in evidence:
            name = item["source_file"]
            assert intervals[name] in item["quote"] and item["quote"] in originals[name].decode("utf-8"), item

        registered = http.get(run_path + "/files")["items"]
        assert len(registered) == 2 and {f["name"]: f["sha256"] for f in registered} == digests, registered
        for name, data in originals.items():
            assert http.request("GET", run_path + "/files/" + quote(name), raw=True) == data

        published_counts = counts()
        replay = http.request("POST", "/api/sets", request, 200)
        assert replay["run_id"] == created["run_id"], replay
        http.request("POST", "/api/sets", dict(request, analysis_date="2026-10-20"), 409)
        assert counts() == published_counts
    print("PASS: R71 и R72, конфликт 12 и 24 месяцев, сохранённые оригиналы, SHA-256, повтор и 409.")


def preview_scope(http):
    ids = [f"I{i}" for i in range(10, 25)]
    files = [file(f"{code}.txt", f"Инструкция {code}\nВерсия: 1\n"
                  "1. Объект Вал. Исполнение Б. Интервал контроля: 12 месяцев. Основание: регламент R.")
             for code in ids]
    other = file("I99.txt", "Инструкция I99\n1. Объект Насос. Исполнение Б. Интервал контроля: 9 месяцев. Основание: регламент R99.")
    other_rule = file("R99.txt", "Регламент R99\n1. Объект Насос. Интервал контроля: 9 месяцев.")
    upload = dict(operation_id=str(uuid4()), name="Пятнадцать инструкций", analysis_date="2026-03-01",
                  files=[*files, other, other_rule, rule(12, 1)])
    initial = http.request("POST", "/api/sets", upload, 201)
    path = "/api/sets/" + initial["set_id"] + "/revision-preview"
    proposal = dict(base_run_id=initial["run_id"], analysis_date="2026-03-01", replace_name="регламент.txt",
                    file=rule(18, 2))
    changes = http.request("POST", path, proposal)["cards"]
    expected_cases = {f"{code}/1" for code in ids}
    assert {c["case_id"] for c in changes} == expected_cases
    assert all(c["before"]["verdict"] == "compatible" and c["after"]["verdict"] == "conflict" for c in changes)
    stationary = http.request("POST", path, dict(proposal, file=rule(12, 2)))["cards"]
    assert {c["case_id"] for c in stationary} == expected_cases
    assert all(c["reason"] == "dependency_rechecked" for c in stationary)
    endpoint = "/api/sets/" + initial["set_id"] + "/revisions"
    published = http.request("POST", endpoint, dict(proposal, operation_id=str(uuid4())), 201)
    report = http.get("/api/runs/" + published["run_id"])["report"]
    assert {a["case_id"] for a in report["alerts"]} == expected_cases
    assert report["work"]["checked"] == 15 and report["work"]["reused_findings"] == 1
    print("PASS: предпросмотр и публикация охватили 15 инструкций, результат по независимой инструкции переиспользован.")


def partial_amendment(http):
    family = ROOT / "evals/arena_rules/holdout/amendment"
    addition = "dopolnenie.txt"
    documents = [file(p.name, p.read_text()) for p in sorted(family.glob("*.txt")) if p.name != addition]
    initial = http.request("POST", "/api/sets", dict(operation_id=str(uuid4()), name="Частичная поправка",
                           analysis_date="2028-08-31", files=documents), 201)
    path = "/api/sets/" + initial["set_id"]
    body = dict(base_run_id=initial["run_id"], analysis_date="2028-09-01", replace_name=None,
                file=file(addition, (family / addition).read_text()))
    preview = http.request("POST", path + "/revision-preview", body)
    inherited = next(c for c in preview["cards"] if c["case_id"] == "I56/7.5")
    assert inherited["reason"] == "dependency_rechecked"
    assert inherited["after"]["verdict"] == "compatible"
    assert any(e["source_file"] == "vypusk.txt" and e["version"] == "1"
               and e["section_id"] == "4.2" for e in inherited["after"]["evidence"])
    result = http.request("POST", path + "/revisions", dict(body, operation_id=str(uuid4())), 201)
    run_path = "/api/runs/" + result["run_id"]
    assert {f["name"] for f in http.get(run_path + "/files")["items"]} == {p.name for p in family.glob("*.txt")}
    changes = {a["case_id"] for a in http.get(run_path)["report"]["alerts"]}
    assert changes == {"I56/7.4", "I56/7.6"}
    print("PASS: отдельная поправка сохраняет файл и цитату базовой редакции и меняет только два решения.")


def expert_review(http):
    documents = [file("Стандарт.txt", "Стандарт S55\n1. Объект Кассета. Интервал контроля составляет 24 месяца."),
                 file("Инструкция.txt", "Инструкция I55\n1. Объект Кассета. Интервал контроля составляет 24 месяца.")]
    old = http.request("POST", "/api/sets", dict(name="Индекс участия эксперта", operation_id=str(uuid4()),
                       analysis_date="2026-04-01", files=documents), 201)
    path = "/api/sets/" + old["set_id"]
    body = dict(base_run_id=old["run_id"], analysis_date="2026-04-01", replace_name=None,
                file=file("Регламент.txt", "Регламент R55\n1. Объект Кассета. Интервал контроля составляет 12 месяцев."))
    preview = http.request("POST", path + "/revision-preview", body)["cards"]
    c, = preview
    assert (c["before"]["verdict"], c["after"]["verdict"]) == ("compatible", "compatible")
    assert c["before"]["expert_review"]["score"] == 0
    review = c["after"]["expert_review"]
    assert review["score"] == .70 and review["threshold"] == .4575 and review["scale_max"] == .75 and review["required"]
    assert review["reason_code"] == "uncertain_authority" and "S55" in review["question"] and "R55" in review["question"]
    new = http.request("POST", path + "/revisions", dict(body, operation_id=str(uuid4())), 201)
    event, = [a for a in http.get("/api/alerts")["items"] if a["run_id"] == new["run_id"]]
    card = http.get("/api/runs/" + new["run_id"] + "/cards/" + quote(event["case_id"], safe=""))
    assert card["after"] == c["after"] and card["before"] == c["before"]
    print("PASS: совместимый пункт сохранён, смена индекса с 0 до 0,70 дошла до алерта и карточки.")
    return new["run_id"]


if __name__ == "__main__":
    with stack() as clients:
        real_demo(*clients)
        preview_scope(clients[0])
        partial_amendment(clients[0])
        expert_review(clients[0])
