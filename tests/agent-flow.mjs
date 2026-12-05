import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { chromium } from "playwright-core";

// Use a separate demo service: these flows publish synthetic sets and revisions.
const origin = process.env.LUMO_TEST_URL || "http://127.0.0.1:5188";
let browser;
before(async () => {
  browser = await chromium.launch({ executablePath: process.env.LUMO_CHROME || undefined });
});
after(async () => browser?.close());

async function workspace(t, width = 1440) {
  const page = await browser.newPage({
    baseURL: origin,
    viewport: { width, height: 900 },
    reducedMotion: width < 960 ? "reduce" : "no-preference",
  });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(async () => {
    await page.context().close();
    assert.deepEqual(errors, []);
  });
  await page.goto("/");
  return page;
}
const command = (page, name) => page.locator('#thread [data-action="' + name + '"]').last();
const session = (page) => page.evaluate(() => JSON.parse(sessionStorage.getItem("lumo-editor-session-v1")));
async function ask(page) {
  await page.locator("#entry").fill("Какой срок проверки у Кедра?");
  await page.locator("#entry").press("Enter");
}
async function preview(page) {
  await command(page, "accept").click();
  await command(page, "preview").click();
  await command(page, "publish").waitFor();
}
async function read(page, path) {
  const response = await page.request.get(path);
  assert.equal(response.status(), 200);
  return response.json();
}
for (const width of [1440, 390]) {
  test("Кедр, редакция P84, уведомление и Иней при ширине " + width, async (t) => {
    const page = await workspace(t, width);
    await ask(page);
    const accept = command(page, "accept");
    await accept.waitFor();
    assert.match(await page.locator("#thread").innerText(), /0,45/);
    const actionSize = (button) => button.evaluate((el) => [el.offsetWidth, el.offsetHeight]);
    assert.deepEqual(await actionSize(accept), await actionSize(command(page, "refer")));
    const [left, right] = await page.evaluate(() => [
      document.querySelector(".identity").getBoundingClientRect().left,
      innerWidth - document.querySelector("#bell").getBoundingClientRect().right,
    ]);
    assert.ok(Math.abs(left - right) <= 1);
    const { base } = await session(page);
    const original = await read(page, "/api/runs/" + base);
    const finding = original.report.findings.find((f) => f.case_id === "D17/41");
    const citation = finding.evidence.find((ev) => ev.doc_id === "P84");
    assert.equal(finding.recommended_months, 18);
    const related = page.locator("details.related-finding").first();
    assert.equal(await related.locator("summary").textContent(), "В пункте 46 срок верный — 18 месяцев");
    assert.equal(await related.getAttribute("open"), null);
    await related.locator("summary").press("Enter");
    await related.getByRole("button", { name: /Инструкция D17.*Пункт 46 · Редакция 2/ }).click();
    await page.locator('.is-cited[data-point="46"] blockquote').filter({ hasText: "18 месяцев" }).waitFor();
    await page.locator("#document-reader").press("Escape");
    await related.locator("summary").press("Enter");
    await page.locator('.cite[data-doc="P84.txt"]').first().click();
    const quote = page.locator(".is-cited blockquote");
    await quote.waitFor();
    assert.equal(await quote.textContent(), citation.quote);
    if (width < 960) await page.locator("#document-reader").press("Escape");
    await preview(page);
    const sets = (await read(page, "/api/sets")).items;
    assert.equal(sets.find((s) => s.set_id === original.set_id).run_id, base);
    await command(page, "publish").click();
    await command(page, "frost").waitFor();
    const { revised } = await session(page);
    const updated = await read(page, "/api/runs/" + revised);
    assert.equal(updated.parent_run_id, base);
    assert.equal(updated.report.findings.find((f) => f.case_id === "D17/46").recommended_months, 24);
    const currentCite = page.locator('.cite[data-run="' + revised + '"][data-doc="P84.txt"]').first();
    await currentCite.click();
    await quote.filter({ hasText: "24 месяца" }).waitFor();
    if (width < 960) await page.locator("#document-reader").press("Escape");
    await page.locator("#bell").click();
    const unread = page.locator(".notice-item.unread").first();
    await unread.waitFor();
    const id = await unread.getAttribute("data-notice");
    if (width === 1440) {
      await page.route(
        /\/cards\/.+$/,
        (route) => route.fulfill({ status: 503, json: { detail: "Повторите открытие карточки." } }),
        { times: 1 },
      );
      await unread.click();
      await command(page, "retry").waitFor();
      assert.equal((await read(page, "/api/alerts")).items.find((n) => n.id === id).read_at, null);
      await command(page, "retry").click();
    } else await unread.click();
    await page.getByRole("heading", { name: "Пункт из уведомления" }).waitFor();
    await page.waitForFunction((id) => !document.querySelector('[data-notice="' + id + '"].unread'), id);
    assert.ok((await read(page, "/api/alerts")).items.find((n) => n.id === id).read_at);
    await page.reload();
    await command(page, "frost").waitFor();
    await page.locator("#bell").click();
    await page.locator('[data-notice="' + id + '"]:not(.unread)').waitFor();
    await page.locator("#bell").click();
    await command(page, "frost").click();
    await command(page, "refer").waitFor();
    assert.match(await page.locator("#thread").innerText(), /P16/);
    assert.match(await page.locator("#thread").innerText(), /0,70/);
    await command(page, "refer").click();
    await page.getByRole("heading", { name: "Вопрос эксперту сохранён" }).waitFor();
    await page.reload();
    await page.getByText("Вы сохранили вопрос эксперту").waitFor();
  });
}

test("Вывод меняется вместе с исходным документом; старые отчёты без оценки", async (t) => {
  const page = await workspace(t);
  await page.route("**/api/sets", async (route) => {
    const body = route.request().postDataJSON();
    const sample = body.files.find((f) => f.name === "P84.txt");
    const updated = Buffer.from(sample.content_base64, "base64")
      .toString("utf8")
      .replace("18 месяцев", "21 месяц");
    sample.content_base64 = Buffer.from(updated).toString("base64");
    await route.continue({ postData: JSON.stringify(body) });
  });
  const warning = "Проверьте пометку <b>черновик</b>.";
  await page.route(/\/api\/runs\/[a-f0-9-]+$/, async (route) => {
    const upstream = await route.fetch();
    const json = await upstream.json();
    for (const f of json.report.findings) delete f.expert_review;
    json.report.warnings.push(warning);
    json.report.coverage.unprocessed.push({
      source_file: "D17.txt",
      section_id: "99",
      reason: "Нужно уточнить условие проверки.",
    });
    await route.fulfill({ response: upstream, json });
  });
  await ask(page);
  await command(page, "accept").waitFor();
  const thread = page.locator("#thread");
  assert.match(await thread.innerText(), /21 месяц/);
  assert.match(await thread.innerText(), /не передал оценку/);
  assert.equal(await thread.getByText(warning, { exact: true }).count(), 1);
  assert.match(await thread.innerText(), /D17.txt · 99 · Нужно уточнить условие проверки/);
  assert.equal(await thread.locator("b").filter({ hasText: "черновик" }).count(), 0);
  const { base } = await session(page);
  const actual = await read(page, "/api/runs/" + base);
  assert.equal(actual.report.findings[0].recommended_months, 21);
  await thread.locator('.cite[data-doc="P84.txt"]').first().click();
  await page.locator(".is-cited blockquote").filter({ hasText: "21 месяц" }).waitFor();
});

test("Повтор создания и публикации после потери успешного ответа", async (t) => {
  const page = await workspace(t);
  const received = new Map();
  await page.route(/\/api\/sets(?:\/[a-f0-9-]+\/revisions)?$/, async (route) => {
    const key = route.request().url();
    const operation = route.request().postDataJSON().operation_id;
    const upstream = await route.fetch();
    assert.ok(upstream.ok());
    const ref = await upstream.json();
    if (!received.has(key)) {
      received.set(key, { operation, run: ref.run_id });
      await route.abort("failed");
    } else {
      assert.deepEqual(received.get(key), { operation, run: ref.run_id });
      await route.fulfill({ response: upstream, json: ref });
    }
  });
  await ask(page);
  await command(page, "retry").click();
  await preview(page);
  await command(page, "publish").click();
  await command(page, "retry").click();
  await command(page, "frost").waitFor();
  assert.equal(received.size, 2);
});

test("Отмена после ошибки публикации исключает повторную запись", async (t) => {
  const page = await workspace(t);
  let attempts = 0;
  await page.route(/\/revisions$/, async (route) => {
    attempts++;
    await route.fulfill({ status: 503, json: { detail: "Временная ошибка до записи" } });
  });
  await ask(page);
  await preview(page);
  const { base } = await session(page);
  await command(page, "publish").click();
  await command(page, "retry").waitFor();
  await command(page, "cancel-preview").click();
  await command(page, "preview").waitFor();
  assert.equal(await command(page, "retry").count(), 0);
  assert.equal(await command(page, "publish").count(), 0);
  assert.equal(attempts, 1);
  assert.equal((await session(page)).revised, undefined);
  assert.ok((await read(page, "/api/sets")).items.some((set) => set.run_id === base));
});

test("Уведомление Кедра меняет контекст вопроса после перехода к Инею", async (t) => {
  const page = await workspace(t);
  await ask(page);
  await preview(page);
  await command(page, "publish").click();
  await command(page, "frost").click();
  await command(page, "refer").waitFor();
  const { revised, frost } = await session(page);
  const original = await read(page, "/api/runs/" + revised);
  const card = original.report.findings.find((f) => f.case_id === "D17/41");
  await page.locator("#bell").click();
  await page.locator(".notice-item").filter({ hasText: "пункт 41" }).first().click();
  await page.getByRole("heading", { name: "Пункт из уведомления" }).waitFor();
  await page.locator("#reply").fill("Почему D17/41?");
  await page.locator("#reply-send").click();
  const answer = page.locator("#thread .agent-message").last();
  const score = card.expert_review.score.toLocaleString("ru-RU", { minimumFractionDigits: 2 });
  await answer.getByText(score + " из 1", { exact: true }).waitFor();
  assert.ok(await answer.locator('.cite[data-run="' + revised + '"][data-section="41"]').count());
  assert.equal(await command(page, "refer").count(), 0);
  await page.reload();
  await command(page, "frost").click();
  await command(page, "refer").waitFor();
  assert.equal((await session(page)).active, frost);
});

test("409 после чужой публикации требует предпросмотра на актуальной базе", async (t) => {
  const page = await workspace(t);
  await ask(page);
  const previewRequest = page.waitForRequest((r) => r.url().endsWith("/revision-preview"));
  await preview(page);
  const request = await previewRequest;
  const url = request.url().replace(/revision-preview$/, "revisions");
  const body = request.postDataJSON();
  const competing = await page.request.post(url, { data: { ...body, operation_id: crypto.randomUUID() } });
  assert.equal(competing.status(), 201);
  const head = (await competing.json()).run_id;
  await command(page, "publish").click();
  await command(page, "reload-head").click();
  const next = page.waitForRequest((r) => r.url().endsWith("/revision-preview"));
  await command(page, "preview").click();
  assert.equal((await next).postDataJSON().base_run_id, head);
  await command(page, "publish").waitFor();
  assert.equal((await session(page)).revised, undefined);
});

test("Сброс во время запроса сохраняет новый пустой диалог", async (t) => {
  const page = await workspace(t);
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const intercepted = page.waitForRequest((r) => r.url().endsWith("/api/sets"));
  await page.route("**/api/sets", async (route) => {
    await gate;
    await route.fulfill({ status: 503, body: "Сервис временно недоступен" }).catch(() => {});
  });
  await ask(page);
  await intercepted;
  await page.locator(".typing-dots").waitFor();
  await page.locator(".brand-home").click();
  await page.locator('#detail [data-action="reset"]').click();
  release();
  await page.waitForLoadState("networkidle");
  assert.equal(await page.locator("#home").isVisible(), true);
  assert.equal(await page.locator("#thread").innerText(), "");
  assert.equal((await session(page)).opened, false);
});

test("Первое приветствие, выбор учебных файлов и ручной запрос эксперту", async (t) => {
  const page = await workspace(t, 320);
  await page.locator("#entry").fill("Привет");
  await page.locator("#first-send").click();
  await command(page, "analyze").waitFor();
  await page.locator("#reply-form [data-action=files]").click();
  await page.locator("#detail [data-sample]").first().click();
  await page.getByText("41. Объект Кедр.", { exact: false }).first().waitFor();
  await page.locator("#close-detail").click();
  await command(page, "analyze").click();
  await command(page, "refer").click();
  await command(page, "preview").waitFor();
  const { base } = await session(page);
  assert.equal((await read(page, "/api/runs/" + base + "/decisions")).items.at(-1).action, "referred");
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  await page.locator("#reply").fill("На каком основании?");
  await page.locator("#reply").press("Enter");
  await page.locator("#thread article").last().getByText("0,45 из 1", { exact: true }).waitFor();
});
