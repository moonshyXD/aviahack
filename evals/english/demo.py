"""Upload the historical demonstration pack and download its verified reports."""
import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evals.txt_load.run import Client, readable_quotes, source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    client = Client(args.url)
    data = args.pdf.read_bytes()
    if sha256(data).hexdigest() != "fda202cbdb33ca2f7955d597eccadcdb5c86d836424dcb8051287105f0551a7a":
        parser.error("Ожидается исходная публикация EASA AD 2024-0053 от 23 февраля 2024 года.")
    manual = Path(__file__).with_name("demo").joinpath("instruction.txt").read_text()
    files = [source("instruction.txt", manual),
             dict(name=args.pdf.name, content_base64=base64.b64encode(data).decode())]
    rid = client.request("POST", "/api/sets", dict(name="EASA AD 2024-0053 и учебная инструкция",
                         operation_id=str(uuid4()), analysis_date="2024-04-01", files=files), status=(201,))["run_id"]
    contents = {fmt: client.request("GET", f"/api/runs/{rid}/export/{fmt}", binary=True)
                for fmt in ("json", "html", "docx")}
    assert set(json.loads(contents["json"])) == {"findings"}
    report = client.request("GET", f"/api/runs/{rid}")["report"]
    page, word = readable_quotes(contents["html"], contents["docx"])
    cards = {card["case_id"]: card for card in report["findings"]}
    assert {key: c["verdict"] for key, c in cards.items()} == {
        "I85/1": "conflict", "I85/2": "compatible", "I85/3": "needs_expert"}
    for c in cards.values():
        core, = [e for e in c["evidence"] if e["source_file"] == args.pdf.name and e["section_id"] == "3"]
        assert core["scope_quote"] == "Page 3 of 4"
        for e in c["evidence"]:
            assert e["quote"] in page and e["quote"].replace("\r\n", "\n") in word
        assert c["reason"] in page and c["reason"] in word
    args.destination.mkdir(parents=True, exist_ok=True)
    for fmt, content in contents.items():
        (args.destination / f"report.{fmt}").write_bytes(content)
    (args.destination / "instruction.txt").write_text(manual)
    print(rid, {k: v["verdict"] for k, v in cards.items()})


if __name__ == "__main__":
    main()
