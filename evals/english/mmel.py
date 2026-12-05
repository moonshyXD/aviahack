"""Submit real original PDFs plus controlled RU/EN instructions to a local test service."""
import argparse
import base64
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evals.txt_load.run import Client, readable_quotes, source
from pypdf import PdfReader


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("originals", type=Path)
    parser.add_argument("--url", required=True, help="Local service in which to create the test set")
    args = parser.parse_args()
    pages = [page.extract_text() for page in PdfReader(args.originals / "EASA_AD_2025_0103.pdf").pages]
    pdfs = sorted(args.originals.glob("*.pdf"))
    files = [dict(name=pdf.name, content_base64=base64.b64encode(pdf.read_bytes()).decode()) for pdf in pdfs]
    english = ("Work instruction I861\ncreated_for_testing: true\nBasis: EASA AD 2025-0103, paragraph 1\n"
               "1. Within 4 months after the effective date of this AD, implement the instructions of the MMEL items, "
               "inform all flight crews, and thereafter operate the aeroplane accordingly.\n"
               "2. Within 3 months after the effective date of this AD, implement the instructions of the MMEL items, "
               "inform all flight crews, and thereafter operate the aeroplane accordingly.\n"
               "3. Within 4 months after the effective date of this AD, inspect the pump.")
    russian = Path(__file__).with_name("demo").joinpath("mmel-ru.txt").read_text()
    files.extend([source("mmel-en.txt", english), source("mmel-ru.txt", russian)])
    client = Client(args.url)
    run = client.request("POST", "/api/sets", dict(name="QA · MMEL · EN и RU", operation_id=str(uuid4()),
                         analysis_date="2026-12-05", files=files), status=(201,))["run_id"]
    path = "/api/runs/" + run
    report = client.request("GET", path)["report"]
    cards = {c["case_id"]: c for c in report["findings"]}
    labels = {f"{code}/{i}": verdict for code in ("I861", "I862")
              for i, verdict in enumerate(("conflict", "compatible", "needs_expert"), 1)}
    assert {k: v["verdict"] for k, v in cards.items()} == labels, {k: v["reason"] for k, v in cards.items()}
    for key, card in cards.items():
        if labels[key] == "needs_expert":
            continue
        ev = {e["role"]: e for e in card["evidence"]}
        assert ev["target_instruction"]["quote"] in (english if key.startswith("I861") else russian)
        rule = ev["general_requirement"]
        assert rule["source_file"] == "EASA_AD_2025_0103.pdf" and rule["section_id"] == "1"
        assert rule["quote"] in pages[1] and rule["scope_quote"] == "Page 2 of 3" and "Within 3 months" in rule["quote"]
        assert ev["alternative_method"]["section_id"] == "2" and ev["alternative_method"]["quote"] in pages[1]
        assert "Пункт 2" in card["reason"] and "3 мес." in card["reason"]
        if labels[key] == "conflict":
            assert "4 мес." in card["reason"] and "3 мес." in card["proposal"]
        scope = [e for e in card["evidence"] if e["role"] == "applicability_context"]
        assert any("05948" in e["quote"] and e["quote"] in pages[0] for e in scope)
        assert any("already" in e["quote"] and e["quote"] in pages[1] for e in scope)
    assert len(client.request("GET", path + "/files")["items"]) == len(files)
    export = client.request("GET", path + "/export/json")
    assert set(export) == {"findings"} and len(export["findings"]) >= len(report["findings"])
    html, word = readable_quotes(*[client.request("GET", path + "/export/" + fmt, binary=True) for fmt in ("html", "docx")])
    for key in ("I861/1", "I862/1"):
        citation = next(e["quote"] for e in cards[key]["evidence"] if e["role"] == "general_requirement")
        for text in (html, word):
            assert cards[key]["reason"] in text and citation.replace("\r\n", "\n") in text
    print(json.dumps({"run_id":run, "originals":len(pdfs), "verdicts":labels}, ensure_ascii=False))


if __name__ == "__main__":
    main()
