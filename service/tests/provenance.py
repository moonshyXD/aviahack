"""Run against five original EASA PDFs and the independent QA easa-source-check.json."""
import argparse
import base64
import hashlib
import json
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

from .smoke import stack


def upload(name, data, **metadata):
    return dict(name=name, content_base64=base64.b64encode(data).decode("ascii"), **metadata)


def inspect_run(http, run, name, expected):
    path = "/api/runs/" + run["run_id"]
    files = http.get(path + "/files")["items"]
    saved = http.get(path + "/export/json")
    assert saved["files"] == files
    assert saved["report"] == http.get(path)["report"]
    entry, = [f for f in files if f["name"] == name]
    document, = [d for d in saved["report"]["documents"] if d["source_file"] == name]
    for field, value in expected.items():
        assert entry[field] == document[field] == value, (name, field, entry, document)
    return path


def readable_exports(http, path, *expected):
    html = http.request("GET", path + "/export/html", raw=True).decode()
    with ZipFile(BytesIO(http.request("GET", path + "/export/docx", raw=True))) as doc:
        assert doc.testzip() is None
        xml = ElementTree.fromstring(doc.read("word/document.xml"))
        word = [t.text for t in xml.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")]
    for item in expected:
        assert item in html and item in word, item


def check_corpus(http, directory, records):
    for row in records:
        data = (directory / row["source_filename"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == row["artifact_sha"] == row["download_sha256"]
        item = upload(row["doc_id"] + ".pdf", data, source_url="https://unused.invalid/ignored")
        body = dict(name="Оригинал", analysis_date="2026-12-05", files=[item], operation_id=str(uuid4()))
        run = http.request("POST", "/api/sets", body, 201)
        metadata = {k: row[k] for k in ("title", "source_url", "observed_at")}
        path = inspect_run(http, run, item["name"], dict(metadata, provenance_kind="corpus", sha256=row["artifact_sha"]))
        readable_exports(http, path, metadata["title"], metadata["source_url"], "Источник зафиксирован: " + metadata["observed_at"])


def check_manual_upload(http, directory, row):
    name = row["source_filename"]
    modified = (directory / name).read_bytes() + b"\n% different original\n"
    url = "https://example.invalid/evidence.pdf"
    instant = "2026-12-05T00:00:14.071253Z"
    user_file = upload(name, modified, source_url=url, observed_at="2026-12-05T03:00:14.071253+03:00")
    request = dict(operation_id=str(uuid4()), name="Загрузка", analysis_date="2026-12-05", files=[user_file])

    for field, value in [
        ("source_url", "javascript:alert(1)"), ("source_url", "https://a.com\\@b.com"),
        ("source_url", "https://user:password@example.com"), ("source_url", "https://example.com:65536"),
        ("source_url", "https://\nexample.com"), ("source_url", "https://.example.com"),
        ("observed_at", "2026-12-05"), ("observed_at", "2026-12-05T00:00:00"),
        ("observed_at", "2026-12-05T00:00:00+00:64"), ("observed_at", "2026-02-31T12:00:00Z"),
    ]:
        invalid = dict(user_file, **{field: value})
        http.request("POST", "/api/sets", dict(request, files=[invalid]), 422)
    run = http.request("POST", "/api/sets", request, 201)
    expected = dict(source_url=url, observed_at=instant, title=None, provenance_kind="user")
    initial_path = inspect_run(http, run, name, expected)
    readable_exports(http, initial_path, url, "Источник зафиксирован: " + instant, "Сведения об источнике указаны при загрузке.")
    replay = dict(request, files=[dict(user_file, observed_at=instant)])
    assert http.request("POST", "/api/sets", replay)["run_id"] == run["run_id"]
    http.request("POST", "/api/sets", dict(request, files=[dict(user_file, observed_at="2024-01-01T00:00:00Z")]), 409)
    http.request("POST", "/api/sets", dict(request, files=[dict(user_file, source_url=url + "?changed")]), 409)

    def revise(parent, previous_name, new_file):
        body = dict(operation_id=str(uuid4()), base_run_id=parent["run_id"], analysis_date=request["analysis_date"],
                    replace_name=previous_name, file=new_file)
        endpoint = "/api/sets/" + run["set_id"] + "/revisions"
        result = http.request("POST", endpoint, body, 201)
        assert http.request("POST", endpoint, body)["run_id"] == result["run_id"]
        return result

    added = revise(run, None, upload("other.txt", "Справка.\n1. Детали.".encode()))
    inspect_run(http, added, name, expected)
    renamed = revise(added, name, upload("renamed.pdf", modified))
    inspect_run(http, renamed, "renamed.pdf", expected)
    replaced = revise(renamed, "renamed.pdf", upload(name, modified + b"\n"))
    unknown = dict(title=None, source_url=None, observed_at=None, provenance_kind="unknown")
    path = inspect_run(http, replaced, name, unknown)
    readable_exports(http, path, "Адрес источника не указан.", "Время наблюдения не указано.")
    for metadata, missing in [({"source_url": url}, "Время наблюдения не указано."),
                              ({"observed_at": instant}, "Адрес источника не указан.")]:
        replaced = revise(replaced, name, upload(name, modified, **metadata))
        path = inspect_run(http, replaced, name, {**unknown, **metadata, "provenance_kind": "user"})
        readable_exports(http, path, missing)
    inspect_run(http, run, name, expected)


def check_legacy(http, compose, directory, row):
    name = row["source_filename"]
    item = upload(name, (directory / name).read_bytes())
    request = dict(operation_id=str(uuid4()), name="Архив", analysis_date="2026-12-05", files=[item])
    run = http.request("POST", "/api/sets", request, 201)
    legacy_payload = ["Архив", "None", "None", None, "2026-12-05", [[name, row["artifact_sha"]]]]
    old_key = hashlib.sha256(json.dumps(legacy_payload, ensure_ascii=False).encode()).hexdigest()
    run_id = run["run_id"]
    result = compose("exec", "-T", "db", "psql", "-U", "registry", "-Atc",
                     f"UPDATE run_files SET provenance=NULL WHERE run_id='{run_id}'; "
                     f"SELECT fingerprint FROM runs WHERE id='{run_id}'", capture=True)
    assert result.splitlines()[-1] == old_key
    assert http.request("POST", "/api/sets", request)["run_id"] == run_id
    metadata = {key: row[key] for key in ("title", "source_url", "observed_at")}
    inspect_run(http, run, name, dict(metadata, provenance_kind="corpus"))


def check(http, compose, directory, oracle_path):
    records = json.loads(oracle_path.read_text(encoding="utf-8"))
    assert {row["doc_id"] for row in records} == {"2021-0020", "2021-0213", "2022-0064", "2022-0201", "2024-0053"}
    check_corpus(http, directory, records)
    row, = [r for r in records if r["doc_id"] == "2024-0053"]
    check_manual_upload(http, directory, row)
    check_legacy(http, compose, directory, row)
    print("PASS: пять оригиналов по SHA-256, подмена, ручные сведения, ревизии, повторы, JSON, HTML и DOCX.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path)
    parser.add_argument("oracle", type=Path)
    args = parser.parse_args()
    with stack() as (http, compose):
        check(http, compose, args.originals, args.oracle)
