"""Run prelabelled bilingual cases against the CLI or a running private HTTP service."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from evals.txt_load.run import Client, source


def instruction(ad, language, months, confirmed):
    if language == "ru":
        condition = " Модель и конфигурация применимы. Ранее AMP не пересматривалась." if confirmed else ""
        return (f"Инструкция I85\nОснование: EASA AD {ad}, п. 3\n"
                f"2. Пересмотрите утверждённую AMP в течение {months} месяцев после вступления директивы в силу."
                + condition)
    condition = " The model and configuration are applicable. The AMP was not previously revised." if confirmed else ""
    return (f"Work instruction I85\nBasis: EASA AD {ad}, paragraph 3\n"
            f"2. Revise the approved AMP within {months} months after the effective date of this AD." + condition)


def analyze(docs, day, client):
    if client:
        body = dict(operation_id=str(uuid4()), name="EASA bilingual QA", analysis_date=day,
                    files=[source(n, t) for n, t in docs.items()])
        run = client.request("POST", "/api/sets", body, status=(200, 201))["run_id"]
        saved = client.request("GET", f"/api/runs/{run}/export/json")
        assert saved["report"] == client.request("GET", f"/api/runs/{run}")["report"]
        return saved["report"]
    with tempfile.TemporaryDirectory() as tmp:
        for name, value in docs.items():
            (Path(tmp) / name).write_text(value, encoding="utf-8")
        proc = subprocess.run([sys.executable, "-B", "-m", "agent", "analyze", tmp, "--analysis-date", day],
                              cwd=ROOT, check=True, capture_output=True)
        return json.loads(proc.stdout)


def challenge(pages, client):
    def original(ad):
        return "\n".join(p["text"] for p in sorted(
            (p for p in pages if p["doc_id"] == ad), key=lambda p: p["address"]["page"]))
    ad = "2024-0053"
    raw = original(ad)
    target = instruction(ad, "en", 18, True)
    day = "2024-04-01"
    preamble = "accomplished:"
    group = "Paragraph (3) applies only to Group 1 aircraft."
    extended = raw.replace(preamble, preamble + "\n" + group, 1)
    override = "(6) Notwithstanding paragraph (3), a different deadline applies to Group 1."
    altered = raw.replace("Ref. Publications:", override + "\nRef. Publications:", 1)
    assert extended != raw and altered != raw
    previous = original("2022-0201")
    older_manual = instruction("2022-0201", "en", 18, True)
    cases = [
        ("other-origin", raw, target.replace("effective date of this AD", "delivery date of the aircraft"), day, ""),
        ("prior-revision", raw, target.replace("was not previously revised", "was previously revised under Revision 21"), day, ""),
        ("wrong-object", raw, target.replace("Basis:", "Object: ATR 42-500\nBasis:"), day, ""),
        ("header-group", extended, target, day, group),
        ("other-paragraph", altered, target, day, override[4:]),
        ("applicability-field", raw.replace("Definitions:", group + "\nDefinitions:", 1), target, day, group),
        ("new-group-clause", raw.replace("(5) When", "(4.1) " + group + "\n(5) When", 1), target, day, group),
        ("missing-page", raw[:raw.rfind("EASA AD No.:")], target, day, ""),
        ("wrong-ad", raw, target.replace(ad, "2024-9999"), day, ""),
        ("before-effective", raw, target, "2024-03-07", ""),
        ("superseded", raw, older_manual, day, ""),
    ]
    failed = 0
    for name, directive, manual, date, required_quote in cases:
        docs = {"directive.txt": directive, "manual.txt": manual}
        if name == "superseded":
            docs["earlier.txt"] = previous
        report = analyze(docs, date, client)
        try:
            card, = report["findings"]
            assert card["verdict"] == "needs_expert", (card["verdict"], card["reason"])
            assert card["expert_review"]["required"] and card["expert_review"]["question"]
            if required_quote:
                assert any(required_quote in e["quote"] for e in card["evidence"]), required_quote
        except (ValueError, AssertionError) as error:
            print("FAIL", name, str(error)[:200])
            failed += 1
        else:
            print("PASS", name)
    for name, directive in [
        ("stamp-before-heading", "SUPERSEDED\n" + raw),
        ("stamp-inside-limit", raw.replace("Within 12 months", "Within\nSUPERSEDED\n12 months", 1)),
    ]:
        assert directive != raw
        report = analyze({"directive.txt": directive, "manual.txt": target}, day, client)
        try:
            card, = report["findings"]
            assert card["verdict"] == "conflict", card["reason"]
            limit, = [e for e in card["evidence"] if e["doc_id"] == f"EASA AD {ad}" and e["section_id"] == "3"]
            assert limit["scope_quote"] == "Page 3 of 4" and limit["quote"] in directive
            if name == "stamp-inside-limit":
                assert "Within\nSUPERSEDED\n12 months" in limit["quote"]
        except (ValueError, AssertionError) as error:
            print("FAIL", name, str(error)[:200])
            failed += 1
        else:
            print("PASS", name)
    return failed

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages", type=Path, help="JSON array of MCP read_fragment results")
    parser.add_argument("--url")
    args = parser.parse_args()
    pages = json.loads(args.pages.read_bytes())
    client = Client(args.url) if args.url else None
    failures = 0
    for ad, page, day, lang, amount, confirmed, verdict in json.loads(
            Path(__file__).with_name("expected.json").read_bytes())["real"]:
        ordered = sorted((p for p in pages if p["doc_id"] == ad), key=lambda p: p["address"]["page"])
        docs = {f"{ad}.txt": "\n".join(p["text"] for p in ordered),
                "manual.txt": instruction(ad, lang, amount, confirmed)}
        report = analyze(docs, day, client)
        try:
            card, = report["findings"]
            assert card["verdict"] == verdict, (card["verdict"], card["reason"])
            evidence = card["evidence"]
            primary, = [e for e in evidence if e["doc_id"] == f"EASA AD {ad}" and e["section_id"] == "3"]
            assert "Within 12 months" in primary["quote"] and primary["quote"] in ordered[page-1]["text"]
            assert primary["scope_quote"].startswith(f"Page {page} of ")
            assert any(e["section_id"] == "4" and "AMP has been revised" in e["quote"] for e in evidence)
            assert all(e["quote"] in docs[e["source_file"]] for e in evidence)
            if ad == "2021-0213":
                assert any("For that AMP" in e["quote"] and e["scope_quote"] == "Page 3 of 3" for e in evidence)
            if ad == "2024-0053":
                assert any("Revision 21" in e["quote"] for e in evidence)
            print("PASS", ad, lang, amount, confirmed, verdict)
        except (ValueError, AssertionError) as error:
            print("FAIL", ad, lang, amount, confirmed, verdict, str(error)[:200])
            failures += 1
    sys.exit(bool(challenge(pages, client) + failures))


if __name__ == "__main__":
    main()
