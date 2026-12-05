"""Verify a new applicability condition against a saved EN/RU result via the HTTP API."""
import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evals.english.check import instruction
from evals.txt_load.run import Client, source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages", type=Path)
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    client = Client(args.url)
    ad = "2024-0053"
    rows = json.loads(args.pages.read_bytes())
    original = "\n".join(row["text"] for row in sorted((p for p in rows if p["doc_id"] == ad),
                                                       key=lambda p: p["address"]["page"]))
    manual = instruction(ad, "ru", 12, True)
    date = "2024-04-01"
    initial = client.request("POST", "/api/sets", dict(name="EN applicability regression",
        operation_id=str(uuid4()), analysis_date=date, files=[source("reg.txt", original), source("i.txt", manual)]),
        status=(201,))
    rid = initial["run_id"]
    stored = client.request("GET", f"/api/runs/{rid}")
    previous = stored["report"]
    card, = previous["findings"]
    assert card["verdict"] == "compatible"
    line = "Paragraph (3) applies only to Group 1 aircraft."
    edited = original.replace("Definitions:", line + "\nDefinitions:", 1)
    assert edited != original
    body = dict(base_run_id=rid, analysis_date=date, replace_name="reg.txt", file=source("reg.txt", edited))
    path = "/api/sets/" + stored["set_id"]
    client.request("POST", path + "/revision-preview", body)
    revised = client.request("POST", path + "/revisions", dict(body, operation_id=str(uuid4())), status=(201,))
    fresh = client.request("GET", "/api/runs/" + revised["run_id"])["report"]
    now, = fresh["findings"]
    assert now["verdict"] == "needs_expert" and now["case_id"] == card["case_id"]
    assert any(line in e["quote"] for e in now["evidence"])
    event, = [e for e in client.request("GET", "/api/alerts")["items"] if e["run_id"] == revised["run_id"]]
    assert event["case_id"] == card["case_id"] and event["reason"] == "decision_changed"
    assert client.request("GET", f"/api/runs/{rid}/export/json")["report"] == previous
    print("PASS compatible -> needs_expert, one alert, immutable original report")


if __name__ == "__main__":
    main()
