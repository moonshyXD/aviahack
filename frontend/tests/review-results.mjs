import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { randomUUID } from "node:crypto";
import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";

const origin = process.env.LUMO_TEST_URL || "http://127.0.0.1:5188";
const sample = async (name) => readFile(new URL("../src/samples/" + name, import.meta.url), "utf8");
const file = (name, text) => ({ name, content_base64: Buffer.from(text).toString("base64") });
let browser;

async function request(path, body, expected = 200) {
  const response = await fetch(
    origin + "/api" + path,
    body && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
  const result = await response.json();
  assert.equal(response.status, expected, JSON.stringify(result));
  return result;
}
async function createRun() {
  const dates = await sample("D17.txt");
  const regulation = await sample("R63.txt");
  const files = [
    file(
      "D17.txt",
      dates + "\n47. Объект Нить. Масса полной тары составляет 2400 г согласно регламенту R63.",
    ),
    file("P84.txt", await sample("P84-v3.txt")),
    file("R63.txt", regulation + "\n13. Объект Нить. Масса полной тары не должна превышать 2 кг."),
  ];
  return request(
    "/sets",
    { name: "Кедр · проверка журнала", operation_id: randomUUID(), analysis_date: "2026-04-01", files },
    201,
  );
}
const decision = (action, previous_id = null, wording = null) => ({
  action,
  previous_id,
  wording,
  case_id: "D17/41",
  operation_id: randomUUID(),
});
before(async () => {
  browser = await chromium.launch({ executablePath: process.env.LUMO_CHROME || undefined });
});
after(async () => {
  await browser?.close();
});

async function open(t, run, width = 1440) {
  const page = await browser.newPage({
    viewport: { width, height: width < 500 ? 780 : 960 },
    reducedMotion: "reduce",
  });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(async () => {
    await page.context().close();
    assert.deepEqual(errors, []);
  });
  await page.goto(origin + "/?run=" + run.run_id);
  await page.locator("#choose-template").click();
  await page.locator("#results-status").filter({ hasText: "Показано пунктов" }).waitFor();
  return page;
}
const card = (page, id = "D17/41") => page.locator('[data-result-case="' + id + '"]');
const control = (parent, action) => parent.locator('[data-review="' + action + '"]');
async function saved(page) {
  await page.locator("#results-status").filter({ hasText: "Решение сохранено на сервере" }).waitFor();
}
async function capture(page, name) {
  if (process.env.LUMO_QA_OUTPUT) {
    await page.locator("#results").screenshot({ path: join(process.env.LUMO_QA_OUTPUT, name + ".png") });
  }
}

test("Фильтры, цитаты, три решения и полный экспорт во всех форматах", async (t) => {
  const run = await createRun();
  const path = "/runs/" + run.run_id;
  const page = await open(t, run);
  const original = await request(path);
  const initial = await request(path + "/decisions");
  const row = card(page);
  assert.equal(await page.locator(".result-card").count(), 3);
  assert.equal(await row.locator("mark.disputed").innerText(), "24 месяца");
  assert.equal(await row.locator(".proposed-wording mark").innerText(), "18 месяцев");
  assert.equal(await card(page, "D17/47").locator("mark.disputed").innerText(), "2400 г");
  assert.equal(await card(page, "D17/46").locator("mark.confirmed").innerText(), "18 месяцев");
  assert.equal(await card(page, "D17/46").locator(".finding-actions button").count(), 0);
  assert.equal(
    await row.locator("mark.disputed").evaluate((el) => getComputedStyle(el).textDecorationLine),
    "underline",
  );
  const colors = await row
    .locator(".finding-actions button")
    .evaluateAll((els) => els.map((el) => getComputedStyle(el).backgroundColor));
  assert.equal(new Set(colors).size, 4);
  await capture(page, "ed02-desktop");
  await row.getByRole("button", { name: /Приложение P84/ }).click();
  await page.locator('.is-cited[data-point="73"] mark.confirmed').waitFor();
  assert.equal(
    await page.locator(".is-cited blockquote").innerText(),
    original.report.findings[0].evidence.find((ev) => ev.doc_id === "P84").quote,
  );
  await page.locator("#open-results").click();
  await control(row, "accepted").click();
  await saved(page);
  await control(row, "rejected").click();
  await saved(page);
  await control(row, "modified").click();
  const wording = "Проводить проверку каждые 18 месяцев. Пометку «А & Б» занести в <журнал>.";
  await row.locator("textarea").fill(wording);
  await row.getByRole("button", { name: "Сохранить", exact: true }).click();
  await saved(page);
  const journal = await request(path + "/decisions");
  assert.deepEqual(
    journal.items.map((ev) => ev.action),
    ["accepted", "rejected", "modified"],
  );
  assert.deepEqual(
    journal.items.map((ev) => ev.previous_id),
    [null, journal.items[0].id, journal.items[1].id],
  );
  const reviewed = initial.cases.find((item) => item.case_id === "D17/41");
  assert.deepEqual(
    journal.items.map((ev) => [ev.before_text, ev.after_text]),
    [
      [reviewed.original_text, reviewed.proposal],
      [reviewed.proposal, reviewed.original_text],
      [reviewed.original_text, wording],
    ],
  );
  assert.ok(
    journal.items.every(
      (ev) =>
        ev.editor === "editor" &&
        ev.source_file === "D17.txt" &&
        ev.version === "2" &&
        Date.parse(ev.created_at),
    ),
  );

  await page.locator("#result-type").selectOption("units");
  await page.locator("#result-severity").selectOption("info");
  assert.equal(await page.locator(".result-card").count(), 0);
  await control(page, "clear").press("Enter");
  await page.locator("#result-type").selectOption("units");
  await page.locator("#result-severity").selectOption("medium");
  assert.equal(await page.locator(".result-card").count(), 1);
  assert.equal(await page.locator(".result-card").getAttribute("data-result-case"), "D17/47");

  const dir = await mkdtemp(join(tmpdir(), "lumo-report-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  for (const format of ["docx", "html", "json"]) {
    await page.locator("#report-format").selectOption(format);
    const [download] = await Promise.all([page.waitForEvent("download"), control(page, "download").click()]);
    assert.equal(download.suggestedFilename(), "Lumo-" + run.run_id + "." + format);
    await download.saveAs(join(dir, "report." + format));
  }
  const json = JSON.parse(await readFile(join(dir, "report.json"), "utf8"));
  assert.equal(json.run_id, run.run_id);
  assert.deepEqual(json.report.findings, original.report.findings);
  assert.deepEqual(json.decisions, journal.items);
  const htmlText = await page.evaluate(
    (html) => new DOMParser().parseFromString(html, "text/html").body.textContent,
    await readFile(join(dir, "report.html"), "utf8"),
  );
  const doc = spawnSync(
    "python3",
    [
      "-c",
      [
        "import sys, zipfile, xml.etree.ElementTree as ET",
        "with zipfile.ZipFile(sys.argv[1]) as doc:",
        "    assert doc.testzip() is None",
        "    root = ET.fromstring(doc.read('word/document.xml'))",
        "    print('\\n'.join(e.text or '' for e in root.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t')))",
      ].join("\n"),
      join(dir, "report.docx"),
    ],
    { encoding: "utf8" },
  );
  assert.equal(doc.status, 0, doc.stderr);
  for (const content of [htmlText, doc.stdout]) {
    for (const f of original.report.findings) assert.ok(content.includes(f.case_id));
    for (const ev of journal.items) {
      for (const value of [ev.before_text, ev.after_text, ev.created_at, ev.source_file])
        assert.ok(content.includes(value), value);
    }
    assert.ok(content.includes("Журнал решений редактора"));
  }
  const mobile = await open(t, run, 320);
  assert.ok(
    await mobile
      .locator("#results")
      .evaluate(
        (el) => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth,
      ),
  );
  await capture(mobile, "ed02-mobile");
  await control(mobile, "history").press("Enter");
  assert.equal(await mobile.locator(".journal-row").count(), 3);
  await mobile.locator(".journal-row summary").first().press("Enter");
  assert.equal(await mobile.locator(".journal-row dd").nth(1).textContent(), wording);
  await mobile.keyboard.press("Escape");
  assert.equal(await mobile.locator("#results").isVisible(), false);
});

test("Потерянный ответ, конфликт двух окон и сохранение введённого текста", async (t) => {
  const run = await createRun(),
    path = "/runs/" + run.run_id + "/decisions";
  const first = await open(t, run),
    second = await open(t, run);
  let lostId;
  await first.route(
    "**" + path,
    async (route) => {
      lostId = route.request().postDataJSON().operation_id;
      const committed = await route.fetch();
      assert.equal(committed.status(), 201);
      await route.abort("failed");
    },
    { times: 1 },
  );
  await control(card(first), "accepted").click();
  await first
    .locator("#results-status")
    .filter({ hasText: /соедин|запрос|сервис|связ|fetch/i })
    .waitFor();
  await control(card(first), "accepted").click();
  await saved(first);
  assert.deepEqual(
    (await request(path)).items.map((ev) => ev.id),
    [lostId],
  );
  await control(card(second), "modified").click();
  const draft = "Согласовать день проверки с редактором.";
  await card(second).locator("textarea").fill(draft);
  await card(second).getByRole("button", { name: "Сохранить", exact: true }).click();
  await second
    .locator("#results-status")
    .filter({ hasText: /другое решение/ })
    .waitFor();
  assert.equal(await card(second).locator("textarea").inputValue(), draft);
  await card(second).getByRole("button", { name: "Сохранить", exact: true }).click();
  await saved(second);
  assert.equal((await request(path)).items[1].previous_id, lostId);
  assert.equal((await request(path)).items[1].after_text, draft);
});

test("Конкурентные записи, повтор после публикации, архив и новый журнал", async (t) => {
  const run = await createRun(),
    path = "/runs/" + run.run_id + "/decisions";
  const writes = [decision("accepted"), decision("rejected")];
  const res = await Promise.all(
    writes.map((body) =>
      fetch(origin + "/api" + path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    ),
  );
  assert.deepEqual(res.map((r) => r.status).sort(), [201, 409]);
  const accepted = writes[res.findIndex((r) => r.status === 201)];
  const event = (await request(path)).items[0];
  const next = await request(
    "/sets/" + run.set_id + "/revisions",
    {
      operation_id: randomUUID(),
      base_run_id: run.run_id,
      analysis_date: "2026-04-01",
      replace_name: "P84.txt",
      file: file("P84.txt", await sample("P84-v4.txt")),
    },
    201,
  );
  assert.deepEqual(await request(path, accepted), event);
  await request(path, { ...accepted, case_id: "D17/46" }, 409);
  await request(path, decision("modified", event.id, "Новый текст"), 409);
  assert.equal((await request(path)).items.length, 1);
  assert.equal((await request("/runs/" + next.run_id + "/decisions")).items.length, 0);
  const archived = await open(t, run);
  assert.match(await archived.locator("#results-status").innerText(), /Архивная редакция/);
  assert.equal(await archived.locator(".finding-actions button").count(), 0);
  assert.deepEqual((await request("/runs/" + run.run_id + "/export/json")).decisions, [event]);
});

test("Спорный адрес подсвечивает пункт целиком, нехватка источника ведёт к вопросу эксперту", async (t) => {
  const cedar = await createRun();
  const page = await open(t, cedar);
  // A historical text can contain the same evidence quote twice within its numbered section.
  await page.route("**/files/P84.txt", async (route) => {
    const response = await route.fetch();
    const text = await response.text();
    const repeated = text.replace(/^(73\. )(.+)$/m, "$1$2 $2");
    assert.notEqual(repeated, text);
    await route.fulfill({ response, body: repeated });
  });
  await card(page)
    .getByRole("button", { name: /Приложение P84/ })
    .click();
  const quote = page.locator('.is-cited[data-point="73"] blockquote');
  await quote.locator("mark.context").waitFor();
  assert.equal(await quote.locator("mark").innerText(), await quote.innerText());

  const frost = await request(
    "/sets",
    {
      name: "Иней · проверка журнала",
      operation_id: randomUUID(),
      analysis_date: "2026-04-01",
      files: [file("D53.txt", await sample("D53.txt")), file("R42.txt", await sample("R42.txt"))],
    },
    201,
  );
  const review = await open(t, frost, 390);
  const conflict = review.locator(".result-card").filter({ hasText: "Нужен эксперт" }).first();
  assert.deepEqual(await conflict.locator(".finding-actions button").allTextContents(), [
    "Передать эксперту",
  ]);
  assert.equal(
    await conflict.locator("mark.uncertain").evaluate((el) => getComputedStyle(el).textDecorationStyle),
    "dashed",
  );
  await control(conflict, "referred").click();
  await saved(review);
  const report = await request("/runs/" + frost.run_id + "/export/json");
  const event = report.decisions[0];
  assert.equal(event.action, "referred");
  assert.ok(event.question.trim());
  assert.equal(event.after_text, event.before_text);
});
