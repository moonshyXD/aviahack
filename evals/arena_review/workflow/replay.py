"""Локальный прогон QA-SCORE-3. Запускать обычным Python с Playwright."""
import base64
import hashlib
import json
import os
import subprocess
from collections import Counter
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from playwright.sync_api import expect, sync_playwright


BASE = "http://127.0.0.1:18462"
OLD = "d7037a77-649f-4fde-a218-94a31d6bc68a"
DEMO = "88c8c1a6-9ae5-4d84-8060-e5e6e168543e"
DATE = "2026-04-01"
TARGET = "I83/1"
CONTROL = "I83/2"
DB = "aviahack-trout-review-db-1"


def api(path, body=None, status=200):
    data = None if body is None else json.dumps(body).encode()
    req = Request(BASE + "/api" + path, data=data, headers={"Content-Type": "application/json"})
    try:
        response = urlopen(req, timeout=60)
    except HTTPError as exc:
        response = exc
    with response:
        payload = json.load(response)
        assert response.status == status, (path, response.status, payload)
        return payload


def source(name, content):
    return {"name": name, "content_base64": base64.b64encode(content.encode()).decode()}


def rule(months):
    return f"1. Объект Втулка. Интервал контроля составляет {months} месяцев."


def snapshot(run):
    path = "/runs/" + run
    return {key: api(path + key) for key in ("", "/cards", "/files")}


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sql_state(set_id):
    uid = UUID(set_id)
    sql = f"""SELECT s.head,
      (SELECT count(*) FROM runs WHERE set_id=s.id),
      (SELECT count(*) FROM alerts a JOIN runs r ON r.id=a.run_id WHERE r.set_id=s.id),
      (SELECT count(*) FROM run_files f JOIN runs r ON r.id=f.run_id WHERE r.set_id=s.id)
      FROM sets s WHERE s.id='{uid}'"""
    result = subprocess.check_output(["docker", "exec", DB, "psql", "-XAt", "-U", "registry",
                                      "-d", "registry", "-v", "ON_ERROR_STOP=1", "-c", sql], text=True)
    head, runs, alerts, files = result.strip().split("|")
    return [head, int(runs), int(alerts), int(files)]


def assess(finding, score):
    review = finding["expert_review"]
    assert finding["verdict"] == "compatible", finding
    assert (review["score"], review["threshold"], review["required"], review["policy_version"]) == (
        score, .4575, score >= .4575, "expert-review-v3"), review
    if score:
        assert review["reason_code"] == "uncertain_authority", review
        assert all(word in review["question"] for word in ("R83", "S83", "приоритет")), review
    else:
        assert review["reason_code"] == "verified_match" and review["question"] is None, review


def inspect_run(run, target_score):
    snap = snapshot(run)
    report = snap[""]["report"]
    findings = {f["case_id"]: f for f in report["findings"]}
    assert len(report["findings"]) == 2 and set(findings) == {TARGET, CONTROL}, findings
    assess(findings[TARGET], target_score)
    assess(findings[CONTROL], 0)
    cards = snap["/cards"]["items"]
    assert len(cards) == 2 and {c["case_id"]: c["after"] for c in cards} == findings
    return snap


def filter_counts(page, run, case, expected):
    page.goto("about:blank")
    page.goto(f"{BASE}/#run={run}&card={quote(case, safe='')}")
    expect(page.locator("#detail .tag").first).to_be_visible()
    for value, count in zip(("", "compatible", "expert", "conflict"), expected, strict=True):
        page.select_option("#filter", value)
        expect(page.locator("#count")).to_have_text(str(count))
        expect(page.locator("#cards button")).to_have_count(count)
    return page.locator("#detail").inner_text()


def same_tab_link(page):
    filter_counts(page, OLD, "I99/1", (16, 1, 0, 15))
    page.select_option("#filter", "")
    target = f"{BASE}/#run={DEMO}&card=I55%2F1"
    page.goto(target)
    expect(page).to_have_url(target)
    try:
        expect(page.locator("#detail")).to_contain_text("R55, S55", timeout=5000)
        print("same-tab hash followed")
    except AssertionError:
        print("same-tab hash stale", page.locator("#count").inner_text(),
              page.locator("#detail h2").inner_text(), flush=True)
    page.reload()
    expect(page.locator("#detail")).to_contain_text("R55, S55")
    expect(page.locator("#count")).to_have_text("1")


def open_own_alert(page, set_id, run_id, instruction):
    alert, = [a for a in api("/alerts")["items"] if a["set_id"] == set_id and a["run_id"] == run_id]
    assert alert["source_file"] == instruction and alert["case_id"] == TARGET
    page.click("#bell")
    buttons = page.locator("#alerts button").filter(has_text=instruction)
    stamp = page.locator("time[datetime='" + alert["created_at"] + "']")
    button = buttons.filter(has=stamp)
    expect(button).to_have_count(1)
    with page.expect_response(lambda r: r.request.method == "PUT" and
                              r.url == BASE + "/api/alerts/" + alert["id"] + "/read") as read:
        button.click()
    assert read.value.status == 200
    expect(page.locator("#detail h2")).to_be_focused()
    expect(page.locator("#detail")).to_contain_text("R83, S83")
    updated, = [a for a in api("/alerts")["items"] if a["id"] == alert["id"]]
    assert updated["read_at"] and run_id in page.url
    print("owned alert opened", alert["id"])


def propose_in_ui(page, filename, content, replace_name):
    page.click("#revise")
    page.select_option("#old-file", replace_name or "")
    page.fill("#as-of", DATE)
    page.set_input_files("#files", {"name": filename, "mimeType": "text/plain", "buffer": content.encode()})
    page.click("#submit")
    expect(page.locator("#preview")).to_be_visible(timeout=60000)
    result = page.locator(".preview-item").filter(has_text="· п. 1").inner_text()
    page.click("#close")
    return result


def main():
    shared = {rid: digest(snapshot(rid)) for rid in (OLD, DEMO)}
    legacy = snapshot(OLD)[""]["report"]["findings"]
    assert all("expert_review" not in f for f in legacy)
    token = str(uuid4())[:8]
    instruction = "i-" + token + ".txt"
    unchanged = "2. Объект Панель. Интервал контроля составляет 18 месяцев."
    files = [source(name, title + "\n" + rule(24) + "\n" + unchanged)
             for name, title in ((instruction, "Инструкция I83"), ("standard.txt", "Стандарт S83"))]
    body = dict(operation_id=str(uuid4()), name="QA-SCORE-3 " + token, files=files, analysis_date=DATE)
    initial = api("/sets", body, 201)
    set_id, run = initial["set_id"], initial["run_id"]
    assert api("/sets", body)["run_id"] == run
    route = "/sets/" + set_id
    saved = {run: digest(inspect_run(run, 0))}
    print("set", set_id, "initial", run, flush=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("QA_CHROMIUM"))
        print("Chromium", browser.version)
        page = browser.new_page()
        page.set_default_timeout(10000)
        legacy_text = filter_counts(page, OLD, "I99/1", (16, 1, 0, 15))
        assert "индекс участия эксперта не рассчитывался" in legacy_text
        same_tab_link(page)
        anchor = filter_counts(page, DEMO, "I55/1", (1, 1, 1, 0))
        assert all(s in anchor for s in ("индекс 0 из 100", "индекс 70 из 100", "R55, S55", "До изменения", "После изменения"))
        print("hidden_selection_still_visible", page.locator("#cards button").count() == 0
              and page.locator("#detail .tag.compatible").last.is_visible())
        filter_counts(page, run, TARGET, (2, 2, 0, 0))

        for stage, months, old_score, new_score, event_count in (
                ("dispute", 12, 0, .7, 1), ("resolved", 24, .7, 0, 1), ("same", 24, 0, 0, 0)):
            filename = "regulation.txt"
            content = "Регламент R83\n" + rule(months) + ("\n\n" if stage == "same" else "\n")
            replace = None if stage == "dispute" else filename
            proposal = dict(base_run_id=run, analysis_date=DATE, replace_name=replace, file=source(filename, content))
            before = sql_state(set_id)
            previews = [api(route + "/revision-preview", proposal) for _ in range(2)]
            assert previews[0] == previews[1]
            cards = {c["case_id"]: c for c in previews[0]["cards"]}
            card = cards[TARGET]
            assess(card["before"], old_score)
            assess(card["after"], new_score)
            assert card["reason"] == ("decision_changed" if event_count else "dependency_rechecked")
            visible = propose_in_ui(page, filename, content, replace)
            for score in (old_score, new_score):
                assert f"индекс {round(score * 100 / .75)} из 100" in visible, visible
            if new_score:
                assert card["after"]["expert_review"]["question"] in visible, visible
            assert sql_state(set_id) == before

            publish = dict(proposal, operation_id=str(uuid4()))
            result = api(route + "/revisions", publish, 201)
            next_run = result["run_id"]
            assert api(route + "/revisions", publish)["run_id"] == next_run
            api(route + "/revisions", dict(publish, operation_id=str(uuid4())), 409)
            snap = inspect_run(next_run, new_score)
            assert snap[""]["parent_run_id"] == run
            alerts = [a for a in api("/alerts")["items"] if a["run_id"] == next_run]
            expected = Counter({TARGET: 1}) if event_count else Counter()
            for events in [alerts, snap[""]["report"]["alerts"]]:
                assert Counter(a["case_id"] for a in events) == expected, events
                assert all(a["reason"] == "decision_changed" for a in events)
            if alerts:
                item = api("/runs/" + next_run + "/cards/" + quote(TARGET, safe=""))
                assert all(item[key] == card[key] for key in ("before", "after", "reason"))
            after = sql_state(set_id)
            assert after == [next_run, before[1]+1, before[2]+event_count, before[3]+3], after
            detail = filter_counts(page, next_run, TARGET, (2, 2, int(new_score >= .4575), 0))
            if event_count:
                assert all(s in detail for s in ("индекс 0 из 100", "индекс 93 из 100", "R83, S83", "До изменения", "После изменения"))
            print(stage, next_run, "SQL", after[1:], "preview", sorted(cards), "events", len(alerts), flush=True)
            if stage == "dispute":
                open_own_alert(page, set_id, next_run, instruction)
            saved[next_run] = digest(snap)
            run = next_run
        browser.close()
    for rid, prior in (saved | shared).items():
        assert digest(snapshot(rid)) == prior, rid
    print("immutable snapshots", len(saved | shared), "PASS")


if __name__ == "__main__":
    main()
