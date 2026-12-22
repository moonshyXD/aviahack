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
  await page.addInitScript(() => localStorage.setItem("lumo-tutorial-seen", "1"));
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(async () => {
    await page.context().close();
    assert.deepEqual(errors, []);
  });
  await page.goto(origin + "/?run=" + run.run_id);
  await page.locator('#results[open] [data-review="history"]:enabled').waitFor();
  return page;
}
const card = (page, id = "D17/41") => page.locator('[data-result-case="' + id + '"]');
const control = (parent, action) => parent.locator('[data-review="' + action + '"]');
async function openSourceList(container, title) {
  await container.locator(".result-sources > summary").click();
  const group = container.locator(".result-sources .coverage-file > summary").filter({ hasText: title });
  if (await group.count()) await group.first().click();
}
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
  await card(page, "D17/46").locator(".finding-details > summary").click();
  assert.equal(await card(page, "D17/46").locator("mark.confirmed").innerText(), "18 месяцев");
  assert.equal(await card(page, "D17/46").locator(".finding-actions button").count(), 0);
  assert.equal(
    await row.locator("mark.disputed").evaluate((el) => getComputedStyle(el).textDecorationLine),
    "underline",
  );
  const decisions = row.locator(".finding-actions button");
  assert.deepEqual((await decisions.evaluateAll(buttons => buttons.map(button => button.dataset.review))).sort(),
    ["accepted", "modified", "referred", "rejected"]);
  const background = button => button.evaluate(el => getComputedStyle(el).backgroundColor);
  const like = row.getByRole("button", { name: "Принять правку" });
  const dislike = row.getByRole("button", { name: "Отклонить правку" });
  const edit = row.getByRole("button", { name: "Редактировать" });
  const editorBox = await edit.boundingBox();
  const expertBox = await row.getByRole("button", { name: "Передать эксперту" }).boundingBox();
  assert.ok(expertBox.x >= editorBox.x + editorBox.width && Math.abs(expertBox.y - editorBox.y) < 1);
  assert.equal(await like.getAttribute("aria-pressed"), "false");
  assert.equal(await dislike.getAttribute("aria-pressed"), "false");
  assert.equal(await background(like), await background(dislike));
  await capture(page, "ed02-desktop");
  await row.locator(".finding-details > summary").click();
  await openSourceList(row, "Приложение P84");
  await row.getByRole("button", { name: /Приложение P84/ }).first().click();
  await page.locator('.is-cited[data-point="73"] mark.confirmed').waitFor();
  const cited = page.locator('.is-cited[data-point="73"]');
  assert.equal(await cited.evaluate(el => getComputedStyle(el).backgroundImage), "none");
  const toggle = cited.locator(".point-quote > summary");
  const chevron = () => toggle.evaluate(el => getComputedStyle(el, "::after").transform);
  const expandedChevron = await chevron();
  await toggle.click();
  assert.equal(await cited.locator("blockquote").isVisible(), false);
  await page.waitForFunction(() => !document.querySelector('.is-cited .point-quote').open);
  await toggle.press("Enter");
  await cited.locator("blockquote").waitFor();
  assert.equal(await chevron(), expandedChevron);
  assert.equal(
    await page.locator(".is-cited blockquote").innerText(),
    original.report.findings[0].evidence.find((ev) => ev.doc_id === "P84").quote,
  );
  await page.keyboard.press("Escape");
  await page.locator("#open-results").click();
  await like.press("Enter");
  await saved(page);
  assert.equal(await like.getAttribute("aria-pressed"), "true");
  assert.equal(await background(like), "rgb(137, 245, 161)");
  assert.equal(await like.isDisabled(), true);
  await dislike.locator("svg").click();
  await saved(page);
  await page.reload();
  await page.locator('#results[open] [data-review="history"]:enabled').waitFor();
  assert.equal(await dislike.getAttribute("aria-pressed"), "true");
  assert.equal(await background(dislike), "rgb(255, 148, 230)");
  assert.equal(await like.getAttribute("aria-pressed"), "false");
  await edit.click();
  assert.equal(await edit.getAttribute("aria-expanded"), "true");
  const wording = "Проводить проверку каждые 18 месяцев. Пометку «А & Б» занести в <журнал>.";
  assert.ok(await row.locator("textarea").evaluate(el => parseFloat(getComputedStyle(el).fontSize) >= 20));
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
  assert.deepEqual(Object.keys(json), ["findings"]);
  const row41 = json.findings.find(f => f.doc_a === "D17" && f.section_a === "41");
  assert.deepEqual(Object.keys(row41).sort(), ["doc_a", "section_a", "doc_b", "section_b", "object", "type",
    "rule_applied", "unification", "quote_a", "quote_b"].sort());
  assert.equal(row41.doc_b, "P84");
  assert.equal(row41.quote_b, original.report.findings[0].evidence.find(ev => ev.doc_id === "P84").quote);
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
      for (const value of [ev.created_at, ev.source_file])
        assert.ok(content.includes(value), value);
    }
    assert.ok(content.includes(row41.quote_a) && content.includes(row41.quote_b));
    assert.ok(!content.includes(wording));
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
  for (const screen of [page, mobile]) {
    const footer = screen.locator(".results-footer");
    const buttons = await footer.locator("button:visible,select:visible,a:visible").evaluateAll(items =>
      items.map(el => el.getBoundingClientRect().toJSON()));
    const [download, format, upload] = buttons;
    assert.ok(buttons.every(box => box.height >= 44 && box.x >= 0 && box.right <= screen.viewportSize().width));
    assert.equal(download.top, format.top);
    assert.ok(download.right <= format.left);
    if (screen === mobile) {
      assert.ok(upload.top > download.bottom);
      assert.equal(upload.left, download.left);
    } else {
      assert.equal(upload.top, download.top);
      assert.ok(upload.left > format.right);
    }
    const header = await screen.locator(".results-header").boundingBox();
    const title = await screen.locator("#results-title").boundingBox();
    assert.ok(Math.abs((title.x + title.width / 2) - (header.x + header.width / 2)) <= 1);
    assert.equal(await screen.locator("#results-title").evaluate(el => getComputedStyle(el).textAlign), "center");
    assert.equal(await screen.locator("#results-pack").count(), 0);
  }
  await capture(mobile, "ed02-mobile");
  await control(mobile, "history").press("Enter");
  assert.equal(await mobile.locator(".journal-row").count(), 3);
  assert.equal(await mobile.locator(".event-meta").getByText("editor", { exact: true }).count(), 0);
  assert.equal(await mobile.locator(".event-meta time").count(), 3);
  await mobile.locator(".journal-row summary").first().press("Enter");
  assert.equal(await mobile.locator(".journal-row dd").nth(1).textContent(), wording);
  const fontSize = locator => locator.evaluate(el => parseFloat(getComputedStyle(el).fontSize));
  const history = mobile.locator(".journal-row").first();
  assert.equal(await fontSize(history.locator("dd").first()), 16);
  assert.equal(await fontSize(history.locator(".event-meta")), 16);
  await mobile.setViewportSize({ width: 1440, height: 900 });
  assert.ok(await fontSize(history.locator("dd").first()) >= 20);
  assert.ok(await fontSize(history.locator(".event-meta")) >= 17);
  await mobile.setViewportSize({ width: 320, height: 780 });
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
  assert.deepEqual((await request("/runs/" + run.run_id + "/decisions")).items, [event]);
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
  await card(page).locator(".finding-details > summary").click();
  await openSourceList(card(page), "Приложение P84");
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
  const help = conflict.locator(".term-help").filter({ hasText: "Скор участия эксперта" });
  await help.locator("summary").click();
  assert.match(await help.innerText(), /из 100[\s\S]*Граница очереди эксперта[\s\S]*61 из 100 включительно/);
  assert.deepEqual(await conflict.locator(".finding-actions button").allTextContents(), [
    "Передать эксперту",
  ]);
  assert.equal(
    await conflict.locator("mark.uncertain").evaluate((el) => getComputedStyle(el).textDecorationStyle),
    "dashed",
  );
  await control(conflict, "referred").click();
  await saved(review);
  const journal = await request("/runs/" + frost.run_id + "/decisions");
  const event = journal.items[0];
  assert.equal(event.action, "referred");
  assert.ok(event.question.trim());
  assert.equal(event.after_text, event.before_text);
  await conflict.getByRole("button", { name: "Открыть вопрос" }).click();
  const entry = review.locator('.journal-row[data-question-case="' + event.case_id + '"]');
  assert.equal(await entry.evaluate(el => el === document.activeElement), true);
  assert.equal(await entry.locator(":scope > details").getAttribute("open"), "");
  assert.equal(await entry.locator("blockquote").innerText(), event.before_text);
  const quoteSize = () => entry.locator("blockquote").evaluate(el => parseFloat(getComputedStyle(el).fontSize));
  assert.ok(Math.abs((await quoteSize()) - 390 * .043) < .01);
  await review.setViewportSize({ width: 1440, height: 900 });
  assert.ok(await quoteSize() >= 20);
  await review.setViewportSize({ width: 390, height: 780 });
  await entry.locator(".result-sources > summary").click();
  await entry.locator(".result-sources button:visible").first().click();
  await review.locator("#document-reader").waitFor();
});

test("Из диалога открывается выбранный пункт, вопрос и полный отчёт", async t => {
  const run = await createRun();
  const page = await open(t, run, 390);
  await control(page, "close").click();
  assert.equal(await page.locator("#document-reader").isVisible(), false);
  assert.equal(await page.locator("#document-library").isVisible(), false);
  const review = page.getByRole("button", { name: "Рассмотреть правку" }).last();
  await review.click();
  const next = control(page, "next-case");
  await next.waitFor();
  await page.waitForFunction(() => !document.querySelector('[data-review="next-case"]').disabled);
  assert.equal(await page.locator(".result-card").count(), 1);
  assert.equal(await page.locator(".result-card").getAttribute("data-result-case"), await review.getAttribute("data-open-case"));
  await next.click();
  const second = await page.locator(".result-card").getAttribute("data-result-case");
  await page.locator("#case-prompt").fill("Почему?");
  await page.locator("#case-prompt").press("Enter");
  await page.locator("#results").waitFor({ state: "hidden" });
  const result = await request("/runs/" + run.run_id);
  const finding = result.report.findings.find(f => f.case_id === second);
  const answer = page.locator("#thread .agent-message").last();
  await answer.locator(".review-advice").waitFor();
  for (const source of finding.evidence) {
    assert.ok(await answer.locator('.cite[data-section="' + source.section_id + '"]').count());
  }
  await review.click();
  await control(page, "all-cases").click();
  assert.equal(await page.locator(".result-card").count(), result.report.findings.length);
});

test("Пошаговая сверка в чате восстанавливает решение после потери ответа", async t => {
  const run = await createRun();
  const page = await open(t, run, 320);
  await page.goto(origin + "/?chat=1&run=" + run.run_id);
  await page.getByRole("button", { name: "Результаты сверки", exact: true }).click();
  const current = page.locator(".guided-case:has(.guided-controls)");
  const first = await current.getAttribute("data-case");
  const tools = current.locator(".guided-options button");
  for (const width of [1440, 320]) {
    await page.setViewportSize({ width, height: 780 });
    const styles = await tools.evaluateAll(buttons => buttons.map(button => {
      const css = getComputedStyle(button);
      return [css.height, css.borderRadius, css.padding, css.font, css.backgroundColor, css.color];
    }));
    assert.equal(styles.length, 4);
    assert.deepEqual(styles[2], styles[3]);
    assert.deepEqual(styles[0], styles[1]);
    assert.deepEqual(styles[1], styles[2]);
  }
  assert.equal(await current.locator('[data-choice="accepted"] svg, [data-choice="rejected"] svg, [data-choice="modified"] svg').count(), 3);
  const proposal = current.locator(".guided-proposal blockquote");
  await current.locator(".review-details > summary").click();
  await proposal.waitFor();
  assert.ok((await proposal.innerText()).trim());
  assert.equal(await current.getByText("Принять эту правку?").count(), 0);
  await current.getByRole("button", { name: "Редактировать правку" }).waitFor();
  await current.getByRole("button", { name: "Источники", exact: true }).click();
  const sources = page.locator("#detail[open] .source-queue");
  await sources.waitFor();
  const firstSource = await sources.locator("footer [data-doc]").getAttribute("data-doc");
  await sources.locator('.source-switch button[aria-pressed="false"]').first().click();
  assert.notEqual(await sources.locator("footer [data-doc]").getAttribute("data-doc"), firstSource);
  assert.ok((await sources.locator("blockquote").innerText()).trim().length > 0);
  await page.keyboard.press("Escape");
  await current.locator(".guided-score summary").press("Enter");
  const snapshot = await request("/runs/" + run.run_id);
  const score = snapshot.report.findings.find(f => f.case_id === first).expert_review;
  assert.ok((await current.locator(".term-help[open] p").innerText()).includes(Math.round(score.threshold * 100 / score.scale_max).toString()));
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  const observed = [];
  const recorded = Promise.withResolvers();
  await page.route("**/decisions", async route => {
    if (route.request().method() !== "POST") return route.continue();
    observed.push(route.request().postDataJSON().operation_id);
    const response = await route.fetch();
    assert.ok(response.ok());
    if (observed.length === 1) {
      recorded.resolve();
      return; // Перезагрузка прервёт исходный POST до доставки его ответа.
    }
    await route.abort("connectionreset");
  });
  await current.locator('[data-choice="accepted"]').dblclick();
  await recorded.promise;
  await page.reload();
  await current.waitFor();
  const second = await current.getAttribute("data-case");
  assert.notEqual(first, second);
  assert.deepEqual((await request("/runs/" + run.run_id + "/decisions")).items.map(x => x.id), observed);
  assert.equal(observed.length, 1);
  await page.locator("#reply").fill("Почему?");
  await page.locator("#reply").press("Enter");
  await page.locator("#thread article").last().locator(".review-advice").waitFor();
  assert.equal(await page.locator("#thread article").last().locator("[data-case]").getAttribute("data-case"), second);
  await current.locator('[data-choice="modified"]').click();
  await current.locator("textarea").fill("Уточнённая формулировка");
  await current.getByRole("button", { name: "Сохранить", exact: true }).click();
  await page.waitForFunction(id => !document.querySelector('.guided-case[data-case="' + id + '"] .guided-controls'), second);
  const journal = await request("/runs/" + run.run_id + "/decisions");
  assert.equal(journal.items.at(-1).after_text, "Уточнённая формулировка");
});

test("Чат сохраняет черновик при чужом решении и учитывает смену редакции", async t => {
  const run = await createRun();
  const page = await open(t, run, 390);
  await page.goto(origin + "/?chat=1&review=1&run=" + run.run_id);
  const step = page.locator(".guided-case:has(.guided-controls)");
  await step.locator('[data-choice="modified"]').click();
  const draft = "Согласовать срок с редактором.";
  await step.locator("textarea").fill(draft);
  const other = await request("/runs/" + run.run_id + "/decisions", decision("rejected"), 201);
  await step.getByRole("button", { name: "Весь отчёт" }).click();
  await page.locator("#results-list .saved-choice").filter({ hasText: "Отклонено" }).waitFor();
  await control(page, "close").click();
  await step.getByRole("button", { name: "Сохранить", exact: true }).click();
  await step.locator(".guided-status").filter({ hasText: "Решение в журнале изменилось" }).waitFor();
  assert.equal(await step.locator("textarea").inputValue(), draft);
  await page.reload();
  assert.equal(await step.locator("textarea").inputValue(), draft);
  await step.getByRole("button", { name: "Сохранить", exact: true }).click();
  await page.waitForFunction(() => document.querySelector(".guided-case:has(.guided-controls)")?.dataset.case !== "D17/41");
  const journal = await request("/runs/" + run.run_id + "/decisions");
  assert.equal(journal.items.at(-1).previous_id, other.id);
  const next = await request("/sets/" + run.set_id + "/revisions", {
    operation_id: randomUUID(), base_run_id: run.run_id, analysis_date: "2026-04-01",
    replace_name: "P84.txt", file: file("P84.txt", await sample("P84-v4.txt")),
  }, 201);
  await step.locator('[data-choice="modified"]').click();
  const archivedDraft = "Сохранить прежнюю формулировку для обсуждения <п. 2>.";
  await step.locator("textarea").fill(archivedDraft);
  await step.getByRole("button", { name: "Сохранить", exact: true }).click();
  await page.getByRole("heading", { name: "Архивная редакция", exact: true }).waitFor();
  assert.equal(await step.count(), 0);
  await page.reload();
  const field = page.getByLabel(/Ваш черновик/);
  assert.equal(await field.inputValue(), archivedDraft);
  assert.equal(await field.getAttribute("readonly"), "");
  await page.getByRole("button", { name: "Выделить текст для копирования" }).click();
  assert.equal(await field.evaluate(el => el.value.slice(el.selectionStart, el.selectionEnd)), archivedDraft);
  assert.equal((await request("/runs/" + run.run_id + "/decisions")).items.length, 2);
  assert.equal((await request("/runs/" + next.run_id + "/decisions")).items.length, 0);
});

test("Чат повторяет недоставленное решение с тем же идентификатором", async t => {
  const run = await createRun();
  const page = await open(t, run, 390);
  await page.goto(origin + "/?chat=1&review=1&run=" + run.run_id);
  const step = page.locator(".guided-case:has(.guided-controls)");
  const sent = [];
  await page.route("**/decisions", route => {
    if (route.request().method() !== "POST") return route.continue();
    sent.push(route.request().postDataJSON());
    return sent.length === 1 ? route.abort("connectionreset") : route.continue();
  });
  const button = step.locator('[data-choice="accepted"]');
  await button.click();
  await step.getByText("Не удалось подтвердить запись. Повторите сохранение.").waitFor();
  await page.reload();
  await button.click();
  await page.locator('.vote-receipt[data-vote="accepted"]').filter({ hasText: "Принято" }).waitFor();
  assert.equal(sent.length, 2);
  assert.deepEqual(sent[0], sent[1]);
  assert.deepEqual((await request("/runs/" + run.run_id + "/decisions")).items.map(i => i.id), [sent[0].operation_id]);
});

test("Редакторская формулировка синхронизируется в карточке, чате и вопросе эксперту", async t => {
  const run = await createRun();
  const page = await open(t, run);
  await page.goto(origin + "/?chat=1&review=1&run=" + run.run_id);
  const step = page.locator('.guided-case[data-case="D17/41"]').first();
  const bubble = step.locator(".guided-proposal blockquote");
  const suggestion = await bubble.textContent();
  const wording = "Проверять через 9 месяцев. Примечание <А & Б>.";
  await step.locator('[data-choice="modified"]').click();
  await step.locator("textarea").fill("Временная правка");
  assert.equal(await bubble.textContent(), "Временная правка");
  await step.locator("[data-cancel]").click();
  assert.equal(await bubble.textContent(), suggestion);
  await step.getByRole("button", { name: "Весь отчёт" }).click();
  const row = card(page);
  const filters = page.locator("#results-filters");
  assert.equal(await filters.locator("label").first().evaluate(el => getComputedStyle(el).fontSize), "17px");
  assert.equal(await filters.locator("select").first().evaluate(el => getComputedStyle(el).fontSize), "18px");
  const proposal = row.locator(".proposed-wording p");
  await control(row, "referred").click();
  await saved(page);
  const original = await row.locator(".quote-block blockquote").first().textContent();
  await control(row, "modified").click();
  await row.locator("textarea").fill(wording);
  assert.equal(await proposal.textContent(), wording);
  assert.equal(await row.locator(".proposed-wording span").textContent(), "Черновик правки");
  await control(row, "cancel").click();
  assert.equal(await proposal.textContent(), suggestion);
  await control(row, "modified").click();
  await row.locator("textarea").fill(wording);
  await row.locator("button[type=submit]").click();
  await saved(page);
  assert.equal(await proposal.textContent(), wording);
  assert.equal(await bubble.textContent(), wording);
  assert.equal(await row.locator(".quote-block blockquote").first().textContent(), original);
  await control(row, "referred").click();
  await saved(page);
  await control(row, "open-question").click();
  const question = page.locator("[data-question-case]").first();
  assert.equal(await question.locator(".proposed-wording p").textContent(), wording);
  assert.equal(await question.locator("blockquote").textContent(), original);
  await page.goto(origin + "/?run=" + run.run_id);
  await control(row, "modified").click();
  assert.equal(await row.locator("textarea").inputValue(), wording);
  await control(row, "cancel").click();
  await control(row, "accepted").click();
  await saved(page);
  assert.equal(await proposal.textContent(), wording);
  const journal = await request("/runs/" + run.run_id + "/decisions");
  assert.equal(journal.items.at(-1).after_text, wording);
});

test("Приветствие выделяет название комплекта, число файлов и дату отдельными строками", async t => {
  const run = await createRun();
  const page = await open(t, run, 390);
  await page.goto(origin + "/?chat=1&run=" + run.run_id);
  await page.locator("#reply").fill("Привет");
  await page.locator("#reply-send:enabled").waitFor();
  await page.locator("#reply").press("Enter");
  const summary = page.locator(".pack-summary").filter({ hasText: "Здравствуйте!" }).last();
  await summary.waitFor();
  assert.deepEqual(await summary.locator("strong").allTextContents(), ["Открыт комплект", "Файлов", "Дата сверки"]);
  assert.match(await summary.innerText(), /Файлов: 3/);
  assert.equal(await summary.locator("time").innerText(), "01.04.2026");
  const labels = await summary.locator("strong").evaluateAll(items => items.map(el => ({
    y: el.getBoundingClientRect().top, decoration: getComputedStyle(el).textDecorationLine,
  })));
  assert.ok(labels.every((item, index) => item.decoration === "underline" && (!index || item.y > labels[index - 1].y)));
});

test("Меню отчёта и переход из принятого решения к выделенным словам", async t => {
  const run = await createRun();
  const path = "/runs/" + run.run_id + "/decisions";
  const { cases } = await request(path);
  const c = cases.find(item => item.case_id === "D17/41");
  const original = c.proposal.replace("18 месяцев", "30 месяцев") + " <текст>";
  const first = await request(path, decision("modified", null, original), 201);
  const changed = await request(path, decision("modified", first.id, c.proposal), 201);
  const question = await request(path, decision("referred", changed.id), 201);
  const accepted = await request(path, decision("accepted", question.id), 201);
  for (const width of [1440, 320]) {
    const page = await open(t, run, width);
    await control(page, "close").click();
    assert.equal(await page.locator(".chat-foot #chat-download, .chat-foot #chat-questions").count(), 0);
    const menuButton = page.getByRole("button", { name: "Действия с отчётом" });
    await menuButton.press("Enter");
    const menu = page.locator("#report-options");
    const box = await menu.boundingBox();
    assert.ok(box && box.x >= 0 && box.x + box.width <= width);
    await menu.getByRole("button", { name: "Журнал сверки" }).click();
    const latest = page.locator('[data-history-event="' + accepted.id + '"]');
    await latest.getByText("Формулировка принята без изменений.").waitFor();
    assert.equal(await latest.locator("dd").count(), 0);
    await latest.getByRole("button", { name: "Показать последнюю правку" }).click();
    const row = page.locator('[data-history-event="' + changed.id + '"]');
    await row.locator("details[open] ins").waitFor();
    assert.equal(await row.locator("dd").first().textContent(), original);
    assert.deepEqual(await row.locator("ins").allTextContents(), ["18"]);
    assert.ok((await row.locator("del").allTextContents()).includes("30"));
    assert.equal(await row.locator("summary").evaluate(el => el === document.activeElement), true);
    await control(page, "close").click();
    await menuButton.click();
    await menu.getByRole("button", { name: "Вопросы эксперту" }).click();
    await page.locator('[data-question-case="D17/41"]').waitFor();
    await control(page, "close").click();
    await menuButton.click();
    await menu.locator("select").selectOption("html");
    const [download] = await Promise.all([page.waitForEvent("download"), menu.getByRole("link", { name: "Скачать отчёт" }).click()]);
    assert.match(download.suggestedFilename(), /\.html$/i);
    if (width <= 700) await menuButton.click();
    await page.locator("#open-results").click();
    await page.locator('#results[open] [data-review="findings"][aria-pressed=true]').waitFor();
  }
});

async function touchReview(t, reducedMotion, existing) {
  const run = existing ?? await createRun();
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, reducedMotion,
  });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => {
    await page.close();
    assert.deepEqual(errors, []);
  });
  await page.addInitScript(() => localStorage.setItem("lumo-tutorial-seen", "1"));
  await page.goto(origin + "/?chat=1&review=1&run=" + run.run_id);
  const step = page.locator(".guided-case:has(.guided-controls)");
  await step.waitFor();
  await page.evaluate(() => document.fonts.ready);
  const client = await page.context().newCDPSession(page);
  const dispatch = (type, x, y) => client.send("Input.dispatchTouchEvent", {
    type, touchPoints: x === undefined ? [] : [{ x, y, id: 1 }],
  });
  async function drag(dx, dy = 0, x = 195) {
    const box = await step.locator(".review-paper").boundingBox();
    const y = Math.round(box.y + 151);
    await dispatch("touchStart", x, y);
    for (let i = 1; i <= 6; i++) {
      await dispatch("touchMove", Math.round(x + dx * i / 6), Math.round(y + dy * i / 6));
    }
  }
  return { page, run, step, drag, end: () => dispatch("touchEnd"), cancel: () => dispatch("touchCancel") };
}

test("Свайп отменяется при прокрутке, коротком движении и touchcancel. Вправо принять, влево отклонить", async t => {
  const { page, run, step, drag, end, cancel } = await touchReview(t, "no-preference");
  const path = "/runs/" + run.run_id + "/decisions";
  const writes = [];
  page.on("request", r => {
    if (r.method() === "POST" && r.url().endsWith(path)) writes.push(r.postDataJSON());
  });
  const card = step.locator(".review-paper");
  assert.equal(await step.getAttribute("data-case"), "D17/41");
  await drag(56);
  assert.equal(await step.getAttribute("data-ready"), null);
  await end();
  await drag(-124);
  assert.equal(await step.getAttribute("data-direction"), "rejected");
  await cancel();
  await drag(135, 0, 20);
  await end();
  await step.locator(".review-details summary").first().click();
  await page.locator("#chat-scroll").evaluate(el => el.scrollTop = 0);
  await drag(8, -102);
  await end();
  await page.waitForFunction(() => document.querySelector("#chat-scroll").scrollTop > 0);
  await step.locator(".review-details summary").first().click();
  await page.locator("#chat-scroll").evaluate(el => el.scrollTop = 0);
  assert.equal(writes.length, 0);
  await drag(128);
  assert.equal(await step.getAttribute("data-direction"), "accepted");
  assert.equal(await step.getAttribute("data-ready"), "");
  assert.notEqual(await card.evaluate(el => getComputedStyle(el).transform), "none");
  if (process.env.LUMO_QA_OUTPUT) await page.screenshot({path: join(process.env.LUMO_QA_OUTPUT, "swipe-right.png")});
  await end();
  await page.locator('.guided-case[data-case="D17/47"] .guided-controls').waitFor();
  await page.waitForFunction(() => document.querySelector('.guided-case[data-case="D17/47"]')?.inert === false);
  assert.equal(await step.locator("h2").first().evaluate(h => h === document.activeElement), true);
  assert.equal(writes.length, 1);
  await drag(-139);
  if (process.env.LUMO_QA_OUTPUT) await page.screenshot({path: join(process.env.LUMO_QA_OUTPUT, "swipe-left.png")});
  await end();
  await page.locator(".review-finish").waitFor();
  assert.equal(await step.count(), 0);
  assert.deepEqual(writes.map(r => [r.case_id, r.action]), [["D17/41", "accepted"], ["D17/47", "rejected"]]);
  assert.deepEqual((await request(path)).items.map(item => item.id), writes.map(r => r.operation_id));
});

test("После 409 и сбоя чтения свайп заблокирован, повтор обновляет только журнал. При reduced motion карточка неподвижна", async t => {
  const { page, run, step, drag, end } = await touchReview(t, "reduce");
  const path = "/runs/" + run.run_id + "/decisions";
  await request(path, decision("rejected"), 201);
  const methods = [];
  await page.route("**/decisions", async route => {
    const method = route.request().method();
    methods.push(method);
    if (method === "GET" && methods.length === 2) return route.abort("connectionreset");
    const result = await route.fetch();
    assert.equal(result.status(), method === "POST" ? 409 : 200);
    await route.fulfill({ response: result });
  });
  await drag(132);
  assert.equal(await step.getAttribute("data-ready"), "");
  assert.equal(await step.locator(".review-paper").evaluate(el => getComputedStyle(el).transform), "none");
  await end();
  const retry = step.locator("[data-refresh]");
  await retry.waitFor();
  await drag(-140);
  await end();
  assert.ok(await step.locator('[data-choice="accepted"]').isDisabled());
  await retry.press("Enter");
  await step.locator("[data-keep]").waitFor();
  assert.deepEqual(methods, ["POST", "GET", "GET"]);
  await step.locator("[data-keep]").press("Enter");
  assert.equal(await step.getAttribute("data-case"), "D17/47");
  assert.equal((await request(path)).items.length, 1);
});

test("После смены прав черновик остаётся у своего пункта, соседняя правка получает новую операцию", async t => {
  const run = await createRun();
  const page = await open(t, run, 390);
  const old = decision("modified", null, "Формулировка для пункта 41");
  await page.evaluate(([runId, pending]) => {
    sessionStorage.setItem("lumo-guided-pending:" + runId, JSON.stringify(pending));
  }, [run.run_id, old]);
  const sent = [];
  await page.route("**/decisions", async route => {
    if (route.request().method() === "POST") {
      sent.push(route.request().postDataJSON());
      await route.continue();
      return;
    }
    const response = await route.fetch();
    const json = await response.json();
    json.cases.find(item => item.case_id === old.case_id).actions = [];
    await route.fulfill({ response, json });
  });
  await page.goto(origin + "/?chat=1&review=1&run=" + run.run_id);
  const current = page.locator(".guided-case:has(.guided-controls)");
  assert.equal(await current.getAttribute("data-case"), "D17/47");
  const draft = page.getByLabel("Ваш черновик · D17/41");
  assert.equal(await draft.inputValue(), old.wording);
  assert.equal(await draft.isEditable(), false);
  await current.locator('[data-choice="modified"]').click();
  assert.notEqual(await current.locator("textarea").inputValue(), old.wording);
  await current.locator("textarea").fill(old.wording);
  await current.locator('[type="submit"]').click();
  await page.locator(".review-finish").waitFor();
  assert.equal(sent.length, 1);
  assert.equal(sent[0].case_id, "D17/47");
  assert.notEqual(sent[0].operation_id, old.operation_id);
  await page.reload();
  assert.equal(await draft.inputValue(), old.wording);
});

test("Задержанный ответ отчёта не возвращает уже решённый пункт", async t => {
  const run = await createRun();
  const page = await open(t, run);
  await page.goto(origin + "/?chat=1&review=1&run=" + run.run_id);
  const step = page.locator(".guided-case:has(.guided-controls)");
  await step.waitFor();
  const stale = Promise.withResolvers();
  const sent = Promise.withResolvers();
  const release = Promise.withResolvers();
  let hold = true;
  await page.route("**/decisions", async route => {
    if (route.request().method() === "POST") {
      sent.resolve();
      await stale.promise;
    } else if (hold) {
      hold = false;
      const response = await route.fetch();
      stale.resolve();
      await release.promise;
      await route.fulfill({ response });
      return;
    }
    await route.continue();
  });
  await step.locator('[data-choice="accepted"]').press("Space");
  await sent.promise;
  await page.locator("#open-results").click();
  await page.locator('.guided-case[data-case="D17/47"] .guided-controls').waitFor();
  release.resolve();
  await card(page).locator(".saved-choice").filter({hasText: "Принято"}).waitFor();
  await control(page, "close").click();
  await step.locator('[data-choice="rejected"]').press("Enter");
  await page.locator(".review-finish").waitFor();
  assert.equal((await request("/runs/" + run.run_id + "/decisions")).items.length, 2);
});

test("Источники возвращают фокус, поздний текст файла не сбрасывает чат", async t => {
  const { page, step } = await touchReview(t, "reduce");
  const source = step.locator('[data-panel="sources"]');
  const reply = page.locator("#reply");
  const text = "Зачем проверять этот пункт?";
  await reply.fill(text);
  await source.press("Enter");
  const selected = page.locator('.source-switch [aria-pressed="true"]');
  const name = await selected.textContent();
  await selected.press("ArrowRight");
  assert.notEqual(await selected.textContent(), name);
  await page.keyboard.press("Escape");
  assert.ok(await source.evaluate(el => el === document.activeElement));
  const read = Promise.withResolvers();
  const release = Promise.withResolvers();
  const delivered = Promise.withResolvers();
  await page.route("**/files/P84.txt", async route => {
    const response = await route.fetch();
    read.resolve();
    await release.promise;
    await route.fulfill({ response });
    delivered.resolve();
  });
  await source.tap();
  await page.locator(".source-queue [data-doc]").tap();
  await read.promise;
  await page.keyboard.press("Escape");
  await page.locator("#document-reader").waitFor({state: "hidden"});
  await reply.focus();
  const scroll = () => page.locator("#chat-scroll").evaluate(el => el.scrollTop);
  const top = await scroll();
  release.resolve();
  await delivered.promise;
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  assert.equal(await page.locator("dialog[open]").count(), 0);
  assert.equal(await scroll(), top);
  assert.ok(await reply.evaluate(el => el === document.activeElement));
  assert.equal(await reply.inputValue(), text);
});

test("Обязательное участие эксперта исключает оба свайпа и оставляет доступ к источникам", async t => {
  const run = await request("/sets", {
    name: "Иней · проверка жестов", operation_id: randomUUID(), analysis_date: "2026-04-01",
    files: [file("D53.txt", await sample("D53.txt")), file("R42.txt", await sample("R42.txt"))],
  }, 201);
  const { page, step, drag, end } = await touchReview(t, "reduce", run);
  const choices = await step.locator("[data-choice]").evaluateAll(buttons => buttons.map(button => button.dataset.choice));
  assert.deepEqual(choices, ["referred"]);
  for (const distance of [-124, 124]) {
    await drag(distance);
    assert.equal(await step.getAttribute("data-direction"), null);
    await end();
  }
  assert.equal((await request("/runs/" + run.run_id + "/decisions")).items.length, 0);
  await step.locator("[data-panel=sources]").tap();
  await page.locator("#detail[open] blockquote").first().waitFor();
  await page.keyboard.press("Escape");
  await step.locator('[data-choice="referred"]').tap();
  await page.locator(".review-finish").waitFor();
  assert.deepEqual((await request("/runs/" + run.run_id + "/decisions")).items.map(event => event.action), ["referred"]);
});

test("Вкладка папки и действия остаются внутри окна на границах мобильной вёрстки", async t => {
  const { page, step } = await touchReview(t, "reduce");
  for (const width of [320, 390, 697, 700, 701, 768, 830, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const dimensions = await step.evaluate(card => {
      const area = document.querySelector("#chat-scroll");
      const targets = [...card.querySelectorAll(".paper-tab button, .guided-options button")];
      return {
        overflow: area.scrollWidth - area.clientWidth,
        clipped: targets.some(el => {
          const box = el.getBoundingClientRect();
          return box.left < 0 || box.right > innerWidth || box.height < 44;
        }),
      };
    });
    assert.deepEqual(dimensions, { overflow: 0, clipped: false }, String(width));
  }
});
