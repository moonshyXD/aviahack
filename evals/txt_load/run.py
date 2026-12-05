"""Replay frozen TXT cases on a private HTTP deployment. No third-party test dependencies."""
import argparse
import base64
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import json
from math import ceil
from pathlib import Path
import os
import subprocess
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

if __package__:
    from .variants import variant
    from .volume import volume_case
else:
    from variants import variant
    from volume import volume_case

FIXTURES = Path(__file__).with_name("fixtures")
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.lock = threading.Lock()
        self.samples = defaultdict(list)
        self.active = self.peak = 0
        self.statuses = Counter()
        self.publications = set()

    def request(self, method, path, body=None, *, status=(200,), binary=False, operation=None):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        req = Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        start = time.monotonic()
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            try:
                response = urlopen(req, timeout=100)
            except HTTPError as exc:
                response = exc
            with response:
                raw = response.read()
                with self.lock:
                    self.statuses[str(response.status)] += 1
                if response.status not in status:
                    raise ValueError(f"{method} {path}: HTTP {response.status}, {raw[:350]!r}")
                if operation and operation.startswith("export-"):
                    mime = {"json": "application/json", "html": "text/html",
                            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
                    fmt = operation.removeprefix("export-")
                    expect(response.headers.get_content_type() == mime[fmt], ("Неверный тип файла", fmt))
                    expect("attachment" in response.headers.get("Content-Disposition", ""), ("Нет вложения", fmt))
                result = raw if binary else json.loads(raw)
                if operation in {"analyze", "revision"} and "run_id" in result:
                    with self.lock:
                        self.publications.add(result["run_id"])
                return result
        finally:
            with self.lock:
                self.active -= 1
                self.samples[operation or method].append(time.monotonic() - start)

    def metrics(self):
        def stats(values):
            return dict(n=len(values), p95_ms=round(1000 * sorted(values)[ceil(len(values)*.95)-1]),
                        max_ms=round(1000 * max(values)))
        return {key: stats(v) for key, v in self.samples.items()}


def source(name, text):
    return {"name": name, "content_base64": base64.b64encode(text.encode()).decode()}


def expect(test, detail):
    if not test:
        raise AssertionError(str(detail))


class Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = []

    def handle_data(self, value):
        self.values.append(value)


def readable_quotes(html, word):
    page = Visible()
    page.feed(html.decode())
    with ZipFile(BytesIO(word)) as package:
        expect(package.testzip() is None, "DOCX ZIP")
        xml = ElementTree.fromstring(package.read("word/document.xml"))
    texts = []
    for p in xml.iter(WORD+"p"):
        texts.append("".join(node.text or "" if node.tag == WORD+"t" else "\n" if node.tag == WORD+"br" else "\t"
                             for node in p.iter() if node.tag in {WORD+"t", WORD+"br", WORD+"tab"}))
    return page.values, texts


def oracle(findings, expected, docs):
    actual = []
    for f in findings:
        target, = [e for e in f["evidence"] if e["role"] == "target_instruction"]
        for e in f["evidence"]:
            expect(e["source_file"] in docs and e["quote"] and e["quote"] in docs[e["source_file"]],
                   ("Цитата расходится с оригиналом", e))
        actual.append((target["source_file"], str(target["section_id"]), f["verdict"], f))
    remaining = list(actual)
    for wanted in sorted(expected, key=lambda x: -len(x.get("evidence", []))):
        address = (wanted["file"], str(wanted["point"]), wanted["verdict"])
        for row in remaining:
            if row[:3] != address:
                continue
            evidence = row[3]["evidence"]
            if all(any((e["source_file"], str(e["section_id"])) == (file, str(point)) and anchor in e["quote"]
                       for e in evidence) for file, point, anchor in wanted.get("evidence", [])):
                remaining.remove(row)
                break
        else:
            raise AssertionError(("Ожидалось", wanted, "получено", [(r[:3],r[3]["reason"],
                                 [(e["source_file"],e["section_id"],e["quote"]) for e in r[3]["evidence"]]) for r in actual]))
    expect(not remaining, ("Лишние карточки", [r[:3] for r in remaining]))


def examine(client, rid, docs, expected):
    run = "/api/runs/" + rid
    def get(fmt):
        return client.request("GET", run+"/export/"+fmt, binary=fmt != "json", operation="export-"+fmt)
    with ThreadPoolExecutor(max_workers=3) as pool:
        payload, html, word = pool.map(get, ("json","html","docx"))
    report = client.request("GET", run)["report"]
    expect(set(payload) == {"findings"} and len(payload["findings"]) >= len(report["findings"]), "Некорректная ведомость JSON")
    expected_hashes = {name: sha256(value.encode()).hexdigest() for name, value in docs.items()}
    expect({f["name"]: f["sha256"] for f in client.request("GET", run+"/files")["items"]} == expected_hashes, "Оригиналы другой редакции")
    page, text = readable_quotes(html, word)
    cards = client.request("GET", run+"/cards")["items"]
    current = {c["case_id"]:c["after"] for c in cards if c["after"]}
    expect(current == {f["case_id"]:f for f in report["findings"]}, "Отчёт и карточки расходятся")
    for row in payload["findings"]:
        for value in filter(None, (row["quote_a"], row["quote_b"])):
            expect(value in page and value.replace("\r\n", "\n").replace("\r", "\n") in text, ("Цитата или причина отсутствует в выгрузке", value))
    if report["findings"]:
        target = next(e for e in report["findings"][0]["evidence"] if e["role"]=="target_instruction")
        hits = client.request("GET",run+"/search?"+urlencode({"q":target["quote"][:250]}), operation="search")["items"]
        expect(hits and all(h["source_file"] in docs and h["text"] in docs[h["source_file"]] for h in hits),
               "Потеря или смешение источников в поиске")
    oracle(report["findings"], expected, docs)
    return report


def run_case(client, case):
    docs = dict(case["documents"])
    payload = dict(name=case["id"], operation_id=str(uuid4()), analysis_date=case["date"],
                   files=[source(n, t) for n,t in docs.items()])
    def init(_):
        return client.request("POST","/api/sets",payload,status=(200,201),operation="analyze")["run_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        rid, replay = pool.map(init,range(2))
    expect(rid == replay, "Повтор создал второй прогон")
    old = examine(client,rid,docs,case["expected"])
    revision = case.get("revision")
    if not revision:
        return
    set_id=client.request("GET","/api/runs/"+rid)["set_id"]
    path = "/api/sets/"+set_id
    body = dict(base_run_id=rid, analysis_date=revision["date"], replace_name=revision.get("replace"),
                file=source(revision["name"],revision["text"]))
    client.request("POST",path+"/revision-preview",body,operation="preview")
    bodies = [dict(body,operation_id=str(uuid4())) for _ in range(2)]
    def publish(b):
        return client.request("POST",path+"/revisions",b,status=(201,409),operation="revision")
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(publish,bodies))
    ids = [r["run_id"] for r in responses if "run_id" in r]
    expect(len(ids)==1 and sum(r.get("status")==409 for r in responses)==1, "Две конкурирующие публикации")
    if revision.get("replace"):
        del docs[revision["replace"]]
    docs[revision["name"]]=revision["text"]
    revised = examine(client,ids[0],docs,revision["expected"])
    events = [a for a in client.request("GET","/api/alerts")["items"] if a["run_id"]==ids[0]]
    def event_address(a):
        url = "/api/runs/"+ids[0]+"/cards/"+quote(a["case_id"],safe="")
        card = client.request("GET",url)
        finding = card["after"] or card["before"]
        target = next(e for e in finding["evidence"] if e["role"]=="target_instruction")
        read = "/api/alerts/"+a["id"]+"/read"
        expect(client.request("PUT",read)["read_at"]==client.request("PUT",read)["read_at"],"Повторное прочтение")
        return (target["source_file"],str(target["section_id"]),a["reason"])
    expect(Counter(map(event_address,events))==Counter(map(tuple,revision["alerts"])),
           ("Алерты", [(a["case_id"],a["reason"]) for a in events], revision["alerts"]))
    expect(len(events)==len(revised.get("alerts",[])), "События потеряны при доставке")
    expect(client.request("GET","/api/runs/"+rid)["report"]==old,"Изменился исторический отчёт")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url",required=True)
    parser.add_argument("--round",type=int,required=True)
    parser.add_argument("--workers",type=int,default=3)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--volume-seed", type=int)
    parser.add_argument("--seed-base", type=int, default=700)
    parser.add_argument("--acceptance", type=int, choices=(1, 2, 3))
    parser.add_argument("--sites", type=Path, help="Checkout sites with configured read-only MCP")
    args=parser.parse_args()
    if not 1 <= args.round <= 10 or args.workers < 1:
        parser.error("Choose rounds 1–10 and one or more workers")
    client=Client(args.url)
    cases=[]
    hashes={}
    for i in range(1,args.round+1):
        for lane in "abc":
            path=FIXTURES/lane/f"{i:02}.json"
            data=path.read_bytes()
            hashes[str(path.relative_to(FIXTURES))]=sha256(data).hexdigest()
            for case in json.loads(data)["cases"]:
                cases.append((f"{lane}/{i:02}/{case['id']}",case))
    volumes = []
    if args.acceptance and args.round != 10:
        parser.error("Acceptance requires all ten original batches")
    for step in range(1, (args.acceptance or 0) + 1):
        seed = args.seed_base + step
        batches = {1: {1, 4, 7}, 2: {2, 5, 8}, 3: {3, 6, 9, 10}}[step]
        fresh = [(key, variant(case, seed)) for key, case in cases
                 if key[0] in "abc" and int(key.split("/")[1]) in batches]
        cases.extend((f"variants-{seed}/{key}", case) for key, case in fresh)
        large = volume_case(seed)
        cases.append((large["id"], large))
        volumes.append(dict(seed=seed, files=len(large["documents"]), targets=len(large["expected"]),
                            bytes=sum(len(t.encode()) for t in large["documents"].values())))
    frozen = dict(line.split(maxsplit=1)[::-1] for line in
                  FIXTURES.with_name("SHA256SUMS").read_text().splitlines())
    expect(all(frozen[name] == value for name, value in hashes.items()), "Изменился эталон QA")
    volume = {}
    if args.volume_seed is not None:
        case = volume_case(args.volume_seed)
        cases.append((case["id"], case))
        volume = dict(seed=args.volume_seed, files=len(case["documents"]), targets=len(case["expected"]),
                      bytes=sum(len(t.encode()) for t in case["documents"].values()))
    expect(len({key for key, _ in cases})==len(cases),"Повторяющийся идентификатор теста")
    def exercise(entry):
        key,case=entry
        try:
            run_case(client,case)
            return key,None
        except Exception as exc:
            return key,repr(exc)
    start=time.monotonic()
    def read_sites():
        checkout = args.sites.resolve()
        proc = subprocess.run([checkout/".venv/corpus-mcp/bin/python", "-B", Path(__file__).with_name("live_corpus.py").resolve()],
                              cwd=checkout, env={**os.environ, "PYTHONPATH": str(checkout)},
                              timeout=100, check=True, capture_output=True, text=True)
        return json.loads(proc.stdout)

    corpus = None
    with ThreadPoolExecutor(max_workers=args.workers) as pool, ThreadPoolExecutor(max_workers=1) as sources:
        probe = sources.submit(read_sites) if args.sites else None
        results=dict(pool.map(exercise,cases))
        if probe:
            try:
                corpus = probe.result()
            except Exception as exc:
                results["sites"] = repr(exc)
    elapsed=time.monotonic()-start
    failed={k:v for k,v in results.items() if v}
    output=dict(round=args.round,cases=len(cases),failed=failed,peak_requests=client.peak,seconds=round(elapsed,2),
                cases_per_minute=round(len(cases)*60/elapsed,2), http=client.metrics(), inputs=hashes,
                volume=volume, generated_packs=volumes, acceptance=args.acceptance, corpus=corpus, statuses=dict(client.statuses), published_runs=len(client.publications),
                published_per_minute=round(len(client.publications)*60/elapsed, 2))
    args.output.write_text(json.dumps(output,indent=2,ensure_ascii=False))
    print("cases",len(cases),"failed",len(failed),"peak_requests",client.peak,"seconds",round(elapsed,1))
    raise SystemExit(bool(failed))


if __name__=="__main__":
    main()
