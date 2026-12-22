import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

// Use a separate demo service: these flows publish synthetic sets and revisions.
const origin = process.env.LUMO_TEST_URL || "http://127.0.0.1:5188";
let browser;
before(async () => {
  browser = await chromium.launch({ executablePath: process.env.LUMO_CHROME || undefined });
});
after(async () => browser?.close());

async function workspace(t, width = 1440, path = "/") {
  const page = await browser.newPage({
    baseURL: origin,
    viewport: { width, height: 900 },
    timezoneId: "Europe/Moscow",
    reducedMotion: width < 960 ? "reduce" : "no-preference",
  });
  await page.addInitScript(() => localStorage.setItem("lumo-tutorial-seen", "1"));
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(async () => {
    await page.context().close();
    assert.deepEqual(errors, []);
  });
  await page.goto(path);
  return page;
}
const command = (page, name) => {
  if (name === "accept" || name === "refer") {
    return page.locator('.guided-controls [data-choice="' + (name === "accept" ? "accepted" : "referred") + '"]');
  }
  return page.locator('#thread [data-action="' + name + '"]').last();
};
const session = (page) => page.evaluate(() => JSON.parse(sessionStorage.getItem("lumo-editor-session-v1")));
async function ask(page) {
  await page.locator("#entry").fill("Какой срок проверки у Кедра?");
  await page.locator("#entry").press("Enter");
}
async function toggleNotices(page) {
  if (await page.locator("#bell").isVisible()) return page.locator("#bell").click();
  if (await page.locator("#notices").isVisible()) return page.keyboard.press("Escape");
  await page.locator("#report-more").click();
  await page.locator("#mobile-notices").click();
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
    const page = await workspace(t, width, "/?demo=1");
    await ask(page);
    const accept = command(page, "accept");
    await accept.waitFor();
    await page.locator(".review-details > summary").last().click();
    assert.match(await page.locator("#thread").innerText(), /60 из 100/);
    const actionSize = (button) => button.evaluate((el) => el.offsetHeight);
    assert.deepEqual(await actionSize(accept), await actionSize(command(page, "refer")));
    const [left, right] = await page.evaluate(() => [
      document.querySelector(".identity").getBoundingClientRect().left,
      innerWidth - document.querySelector(innerWidth <= 700 ? "#report-more" : "#bell").getBoundingClientRect().right,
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
    await page.keyboard.press("Escape");
    await related.locator("summary").press("Enter");
    await page.locator('.cite[data-doc="P84.txt"]').first().click();
    const quote = page.locator(".is-cited blockquote");
    await quote.waitFor();
    assert.equal(await quote.textContent(), citation.quote);
    await page.keyboard.press("Escape");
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
    await page.keyboard.press("Escape");
    await toggleNotices(page);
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
    await toggleNotices(page);
    await page.locator('[data-notice="' + id + '"]:not(.unread)').waitFor();
    await toggleNotices(page);
    await command(page, "frost").click();
    await command(page, "refer").waitFor();
    assert.match(await page.locator("#thread").innerText(), /P16/);
    await page.locator(".review-details > summary").last().click();
    assert.match(await page.locator("#thread").innerText(), /93 из 100/);
    await command(page, "refer").click();
    await page.getByRole("heading", { name: "Вопрос эксперту сохранён" }).waitFor();
    await page.reload();
    await page.getByText("Вы сохранили вопрос эксперту").waitFor();
    await page.locator("#report-more").click();
    await page.locator("#chat-questions").click();
    const panel = page.locator("#results[open]");
    await panel.locator('[data-review="questions"][aria-pressed="true"]').waitFor();
    const footer = await panel.locator(".results-footer").boundingBox();
    const drawer = await panel.boundingBox();
    assert.ok(Math.abs(footer.y + footer.height - drawer.y - drawer.height) <= 3);
    if (width >= 1000) {
      assert.equal(await panel.evaluate(el => el.matches(":modal")), false);
      if (width >= 1240) {
        const composer = await page.locator("#reply-form").boundingBox();
        const mascotWidth = Math.min(150, Math.max(110, width * .085));
        assert.ok(composer.x >= 10 + mascotWidth + 32);
        assert.ok(composer.x + composer.width <= drawer.x);
      }
      await page.locator("#reply").fill("Вопрос по открытому отчёту");
      assert.ok(await panel.isVisible());
      await page.locator("#reply").fill("");
    }
    const entry = panel.locator(".journal-row").first();
    await entry.waitFor();
    assert.ok((await entry.locator(":scope > p").innerText()).trim().length > 0);
    await panel.press("Escape");
    await page.locator("#report-more").click();
    const [download] = await Promise.all([page.waitForEvent("download"), page.locator("#chat-download").click()]);
    assert.match(download.suggestedFilename(), /\.docx$/i);
  });
}

test("Вывод меняется вместе с исходным документом; старые отчёты без оценки", async (t) => {
  const page = await workspace(t, 1440, "/?demo=1");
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
  await thread.getByText("Подробности сверки", { exact: true }).last().click();
  assert.match(await thread.innerText(), /не передал оценку/);
  assert.equal(await thread.getByText(warning, { exact: true }).count(), 1);
  await thread.locator(".coverage-heading").last().click();
  const documentSummary = thread.locator(".coverage-file > summary").filter({ hasText: "D17.txt" });
  const documentGroup = documentSummary.locator("..");
  assert.equal(await documentGroup.evaluate(node => node.open), false);
  await documentSummary.click();
  assert.match(await documentGroup.innerText(), /Пункт 99 · Нужно уточнить условие проверки/);
  assert.equal(await thread.locator("b").filter({ hasText: "черновик" }).count(), 0);
  const { base } = await session(page);
  const actual = await read(page, "/api/runs/" + base);
  assert.equal(actual.report.findings[0].recommended_months, 21);
  await thread.locator('.cite[data-doc="P84.txt"]').first().click();
  await page.locator(".is-cited blockquote").filter({ hasText: "21 месяц" }).waitFor();
});

test("Повтор создания и публикации после потери успешного ответа", async (t) => {
  const page = await workspace(t, 1440, "/?demo=1");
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
  const page = await workspace(t, 1440, "/?demo=1");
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
  const page = await workspace(t, 1440, "/?demo=1");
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
  const score = Math.round(card.expert_review.score * 100 / card.expert_review.scale_max).toString();
  await answer.getByText(score + " из 100", { exact: true }).waitFor();
  assert.ok(await answer.locator('.cite[data-run="' + revised + '"][data-section="41"]').count());
  assert.equal(await command(page, "refer").count(), 0);
  await page.reload();
  await command(page, "frost").click();
  await command(page, "refer").waitFor();
  assert.equal((await session(page)).active, frost);
});

test("409 после чужой публикации требует предпросмотра на актуальной базе", async (t) => {
  const page = await workspace(t, 1440, "/?demo=1");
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
  const page = await workspace(t, 1440, "/?demo=1");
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
  await page.getByRole("button", { name: "Новый чат", exact: true }).click();
  release();
  await page.waitForLoadState("networkidle");
  assert.equal(await page.locator("#home").isVisible(), true);
  assert.equal(await page.locator("#thread").innerText(), "");
  assert.equal((await session(page)).opened, false);
});

test("Главная открывает маскота, а новый чат сохраняет журнал и очищает поле", async (t) => {
  const page = await workspace(t, 320, "/?demo=1");
  const fresh = page.getByRole("button", { name: "Новый чат", exact: true });
  const root = await page.request.get("/", { maxRedirects: 0 });
  assert.equal(root.status(), 200);
  assert.equal(root.headers().location, undefined);
  assert.equal(await page.locator("#home").isVisible(), true);
  assert.equal(await page.locator("#home .hero-nav, #home .hero-task").count(), 0);

  await ask(page);
  await command(page, "accept").click();
  await command(page, "preview").waitFor();
  const { base } = await session(page);
  const journal = "/api/runs/" + base + "/decisions";
  const saved = (await read(page, journal)).items;
  assert.equal(saved[0].action, "accepted");
  await page.reload();
  await command(page, "preview").waitFor();
  await page.goto("/");
  assert.equal(await page.locator("#home").isVisible(), true);

  await page.goto("/?run=" + base);
  await page.locator('#results[open] [data-review="close"]').click();
  const positions = await page.locator(".pack-picker, .new-chat, #report-more").evaluateAll(els =>
    els.map(el => { const { left, right } = el.getBoundingClientRect(); return { left, right }; }).sort((a,b) => a.left - b.left),
  );
  assert.equal(positions.length, 3);
  assert.ok(positions[0].right <= positions[1].left && positions[1].right <= positions[2].left);
  assert.ok(positions[2].right <= 320);
  await fresh.press("Enter");
  assert.equal(new URL(page.url()).search, "");
  assert.equal(await page.locator("#entry").inputValue(), "");
  assert.ok(await page.locator("#entry").evaluate(el => el === document.activeElement));
  await page.reload();
  assert.equal(await page.locator("#home").isVisible(), true);
  assert.deepEqual((await read(page, journal)).items, saved);
  await page.locator("#entry").fill("Привет");
  await page.locator("#entry").press("Enter");
  await command(page, "results").waitFor();
  assert.equal(await command(page, "analyze").count(), 0);
  assert.notEqual(new URL(page.url()).searchParams.get("run"), base);
});

test("Первое приветствие, выбор учебных файлов и ручной запрос эксперту", async (t) => {
  const page = await workspace(t, 320, "/?demo=1");
  await page.locator("#home .attachment").click();
  await page.locator("#detail [data-sample]").first().click();
  await page.getByText("41. Объект Кедр.", { exact: false }).first().waitFor();
  await page.locator("#close-detail").click();
  await page.locator("#entry").fill("Привет");
  await page.locator("#first-send").click();
  await command(page, "analyze").waitFor();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Прикрепить файлы" }).click();
  assert.ok((await chooser).isMultiple());
  await page.locator("#close-upload").click();
  await command(page, "analyze").click();
  await command(page, "refer").click();
  await command(page, "preview").waitFor();
  const { base } = await session(page);
  assert.equal((await read(page, "/api/runs/" + base + "/decisions")).items.at(-1).action, "referred");
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  await page.locator("#reply").fill("На каком основании?");
  await page.locator("#reply").press("Enter");
  await page.locator("#thread article").last().getByText("60 из 100", { exact: true }).waitFor();
});

test("Загрузка пользовательского комплекта, повтор и происхождение PDF", async (t) => {
  const page = await workspace(t, 390);
  const corpusRequests = [];
  page.on("request", r => { if (new URL(r.url()).pathname === "/api/corpus/current") corpusRequests.push(r.url()); });
  const names = ["I231.docx", "R230-v1.txt", "R230-v2.pdf"];
  const paths = names.map((name) => fileURLToPath(new URL("./fixtures/qa15/" + name, import.meta.url)));
  const sourceUrl = "https://example.org/R230-v2.pdf";
  const posted = [];
  let firstResponse;
  let created;
  await page.route("**/api/sets", async (route) => {
    const body = route.request().postDataJSON();
    posted.push(body);
    if (posted.length > 1) {
      await route.continue();
      return;
    }
    const response = await route.fetch({ timeout: 120_000 });
    firstResponse = response;
    if (response.status() !== 201) {
      await route.fulfill({ response });
      return;
    }
    created = await response.json();
    await route.abort("connectionreset");
  });

  await page.locator('#entry-form [data-action="files"]').click();
  await page.locator("#upload-files").setInputFiles(paths);
  await page.locator("#upload-name").fill("Проверка Витрины");
  await page.locator("#upload-date").fill("2026-07-01");
  await page.getByLabel("URL источника").fill(sourceUrl);
  await page.getByLabel("Время получения (местное)").fill("2026-06-30T00:15:05");
  await page.getByRole("button", { name: "Проверить набор" }).click();
  const retryUpload = page.getByRole("button", { name: "Повторить сверку" });
  await retryUpload.waitFor({ timeout: 120_000 });
  assert.equal(firstResponse.status(), 201, await firstResponse.text());
  await retryUpload.click();
  await page.locator('#thread [data-action="full-report"]').last().click();
  await page.locator("#results[open] .result-card").first().waitFor();
  assert.equal(new URL(page.url()).searchParams.get("run"), created.run_id);
  assert.deepEqual(posted[0], posted[1]);
  assert.equal(posted.length, 2);
  assert.equal(posted[0].analysis_date, "2026-07-01");
  assert.equal(posted[0].name, "Проверка Витрины");
  assert.deepEqual(posted[0].files.map((file) => file.name), names);
  for (const [i, file] of posted[0].files.entries()) {
    assert.equal(file.content_base64, (await readFile(paths[i])).toString("base64"));
    if (i < 2) {
      assert.deepEqual(Object.keys(file).sort(), ["content_base64", "name"]);
    }
  }
  assert.equal(posted[0].files[2].source_url, sourceUrl);
  assert.equal(posted[0].files[2].observed_at, "2026-06-29T21:15:05.000Z");

  const decisions = page.waitForResponse((response) =>
    response.url().endsWith("/decisions") && response.request().method() === "POST" && response.ok());
  await page.locator('#results [data-review="rejected"]').first().click();
  await decisions;
  await page.locator('[data-review="history"]').click();
  await page.locator("#results-list .journal-row").first().waitFor();
  await page.locator('#results [data-action="upload"]').click();
  await page.locator("#upload[open]").waitFor();
  await page.locator("#upload").press("Escape");
  await page.locator('[data-review="findings"]').click();
  await page.locator('.finding-details > summary').first().click();
  await page.locator(".result-sources > summary").first().click();
  await page.locator('[data-review="source"]:visible').first().click();
  await page.locator(".source-download").waitFor();
  await page.locator(".reader-back").click();
  await page.locator('.library-file[data-doc="R230-v2.pdf"]').click();
  await page.locator(".file-details > summary").click();
  await page.locator(".pdf-origin a").waitFor();
  assert.equal(await page.locator(".pdf-origin a").getAttribute("href"), sourceUrl);
  const received = page.locator(".pdf-origin time");
  assert.match(await received.getAttribute("datetime"), /2026-06-29T21:15:05(?:\.000)?Z/);
  assert.match(await received.innerText(), /30 июня 2026.*00:15 МСК/);
  const download = await page.request.get(await page.locator(".source-download").getAttribute("href"));
  assert.deepEqual(await download.body(), await readFile(paths[2]));
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await page.locator("#document-reader .close-btn").click();
  await page.locator("#reply").fill("Какие документы в комплекте?");
  await page.locator("#reply").press("Enter");
  const answer = page.locator("#thread article").last();
  for (const name of names) await answer.getByRole("button", { name, exact: true }).waitFor();
  assert.match(await answer.innerText(), /Проверка Витрины/);
  assert.deepEqual(corpusRequests, []);
});

test("Форма соблюдает границы 32 файлов и 16 МиБ и позволяет исправить комплект", async (t) => {
  const page = await workspace(t);
  await page.locator('#entry-form [data-action="files"]').click();
  const picker = page.locator("#upload-files");
  const rows = page.locator("#upload-list li");
  const text = (name, buffer = Buffer.from("x")) => ({ name, buffer, mimeType: "text/plain" });
  const small = Array.from({ length: 31 }, (_, i) => text("file-" + i + ".txt"));
  const bytesLeft = 16 * 1024 ** 2 - small.length;
  await picker.setInputFiles(small);
  await picker.setInputFiles([text("over.txt", Buffer.alloc(bytesLeft + 1))]);
  assert.match(await page.locator("#upload-file-status").innerText(), /превышает 16 МиБ/);
  assert.equal(await rows.count(), 31);
  await picker.setInputFiles([text("last.txt", Buffer.alloc(bytesLeft))]);
  assert.equal(await rows.count(), 32);
  await picker.setInputFiles([text("extra.txt")]);
  assert.match(await page.locator("#upload-file-status").innerText(), /до 32 файлов/);
  assert.equal(await rows.count(), 32);

  const submissions = [];
  await page.route("**/api/sets", async (route) => {
    const { operation_id, files } = route.request().postDataJSON();
    submissions.push({
      id: operation_id, count: files.length,
      size: files.reduce((total, file) => total + Buffer.byteLength(file.content_base64, "base64"), 0),
    });
    await route.fulfill({ status: 422, json: { detail: "Проверьте содержимое файла." } });
  });
  await page.locator("#upload-submit").click();
  await page.getByText("Проверьте содержимое файла.").waitFor();
  await page.getByRole("button", { name: "Удалить last.txt", exact: true }).click();
  await picker.setInputFiles([text("fixed.txt")]);
  await page.locator("#upload-submit").click();
  await page.getByText("Проверьте содержимое файла.").waitFor();
  assert.deepEqual(submissions.map(({ count, size }) => [count, size]), [[32, 16 * 1024 ** 2], [32, 32]]);
  assert.notEqual(submissions[0].id, submissions[1].id);
});

test("Обычный чат использует текущую публикацию, включая старую учебную сессию", async (t) => {
  const page = await workspace(t);
  const ref = await read(page, "/api/corpus/current");
  const saved = await read(page, "/api/runs/" + ref.run_id);
  const { items: files } = await read(page, "/api/runs/" + ref.run_id + "/files");
  const posts = [];
  let reads = 0;
  page.on("request", r => {
    if (new URL(r.url()).pathname === "/api/corpus/current") reads++;
    if (r.method() === "POST") posts.push(r.url());
  });
  await page.locator('#entry-form [data-action="files"]').click();
  await page.locator("#upload[open]").waitFor();
  await page.keyboard.press("Escape");
  assert.equal(reads, 0);
  await page.locator("#entry").fill("Привет");
  await page.locator("#entry").press("Enter");
  await command(page, "results").waitFor();
  await page.locator("#home").waitFor({ state: "hidden" });
  const [chooser] = await Promise.all([
    page.waitForEvent("filechooser"),
    page.getByRole("button", { name: "Прикрепить файлы", exact: true }).click(),
  ]);
  assert.equal(chooser.isMultiple(), true);
  await chooser.setFiles({ name: "пример.txt", mimeType: "text/plain", buffer: Buffer.from("Текст примера") });
  await page.locator("#upload[open] #upload-list").getByText("пример.txt").waitFor();
  assert.equal(await page.locator("#upload-submit").isEnabled(), true);
  await page.keyboard.press("Escape");
  assert.equal(new URL(page.url()).searchParams.get("run"), ref.run_id);
  assert.match(await page.locator("#thread").innerText(), new RegExp("Файлов: " + files.length));
  assert.ok((await page.locator("#set-caption").innerText()).includes(saved.set_name));
  const allDocuments = page.getByRole("button", { name: "Все документы", exact: true }).last();
  assert.equal(await allDocuments.locator(".action-arrow").isVisible(), false);
  await allDocuments.click();
  const documents = page.locator("#document-library");
  assert.deepEqual(await documents.locator("[data-doc]").evaluateAll(rows => rows.map(row => row.dataset.doc)), files.map(file => file.name));
  assert.equal(await documents.locator("#file-gallery").count(), 0);
  await documents.locator("[data-doc]").last().press("Enter");
  const selectedFile = documents.locator('[aria-current="true"]');
  if (await selectedFile.isVisible()) {
    await page.waitForFunction(() => getComputedStyle(document.querySelector('.library-file[aria-current="true"]')).backgroundColor === "rgb(235, 220, 251)");
  }
  await page.locator(".reader-sheet h3").waitFor();
  assert.equal(await page.locator("#document-reader").evaluate(el => el.matches(":modal")), true);
  assert.equal(await documents.locator('[aria-current="true"]').getAttribute("data-doc"), files.at(-1).name);
  await page.keyboard.press("Escape");
  assert.equal(await documents.locator("[data-doc]").last().evaluate(el => el === document.activeElement), true);
  await page.locator("#document-library .close-btn").click();
  assert.equal(await allDocuments.evaluate(el => el === document.activeElement), true);
  await page.locator("#reply").fill("Какие документы в корпусе?");
  await page.locator("#reply").press("Enter");
  await page.locator("#thread").getByRole("button", { name: files[0].name, exact: true }).click();
  await page.locator("#reader-content .source-download").waitFor();
  assert.match(await page.locator(".source-download").getAttribute("href"), new RegExp(ref.run_id));
  await page.reload();
  await command(page, "results").waitFor();
  assert.equal(await page.locator("#results").isVisible(), false);
  assert.equal(reads, 1);
  if (!saved.report.findings.length && saved.report.coverage?.empty_reason) {
    await page.locator("#reply").fill("Какой срок проверки по этим документам?");
    await page.locator("#reply").press("Enter");
    const answer = page.locator("#thread .agent-message").last();
    await answer.getByText(saved.report.coverage.empty_reason, { exact: true }).waitFor();
    assert.ok((await answer.innerText()).includes(saved.set_name));
  }
  await page.evaluate(() => sessionStorage.setItem("lumo-editor-session-v1",
    JSON.stringify({ opened: true, base: crypto.randomUUID(), operations: {} })));
  await page.goto("/?chat=1");
  await command(page, "results").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("run"), ref.run_id);
  assert.doesNotMatch(await page.locator("#chat").innerText(), /Кедр|Иней|учебный комплект/i);
  assert.equal(reads, 2);
  assert.deepEqual(posts, []);
});

test("Ошибка корпуса даёт повтор и загрузку файлов без подстановки учебного комплекта", async (t) => {
  const page = await workspace(t, 390);
  const posts = [];
  page.on("request", r => { if (r.method() === "POST") posts.push(r.url()); });
  await page.route("**/api/corpus/current", r => r.fulfill({
    status: 503, json: { detail: "Источник текущего корпуса недоступен." },
  }), { times: 1 });
  await page.locator("#entry").fill("Какие документы в корпусе?");
  await page.locator("#entry").press("Enter");
  await command(page, "retry").waitFor();
  assert.match(await page.locator("#thread").innerText(), /Источник текущего корпуса недоступен/);
  await command(page, "upload").click();
  await page.locator("#upload[open]").waitFor();
  await page.keyboard.press("Escape");
  await command(page, "retry").click();
  await command(page, "results").waitFor();
  assert.ok(await page.locator("#thread button[data-doc]").count() > 0);
  assert.doesNotMatch(await page.locator("#chat").innerText(), /Кедр|Иней|учебный комплект/i);
  assert.deepEqual(posts, []);
});

test("Выбор старой редакции в документах открывает архив без права записи", async t => {
  const page = await workspace(t, 390, "/?demo=1");
  await ask(page);
  await command(page, "accept").waitFor();
  const { base } = await session(page);
  await preview(page);
  await command(page, "publish").click();
  await command(page, "frost").waitFor();
  const { revised } = await session(page);
  const old = await read(page, "/api/runs/" + base);
  const fresh = await read(page, "/api/runs/" + revised);
  assert.ok([old, fresh].every(r => r.report.findings.some(f => f.case_id === "D17/41")));
  await page.locator(".pack-picker").click();
  await page.locator("#library-pack").selectOption(base);
  await page.keyboard.press("Escape");
  await page.getByRole("heading", { name: "Архивная редакция", exact: true }).waitFor();
  assert.equal((await session(page)).active, base);
  assert.equal(await page.locator(".guided-controls").count(), 0);
  await page.locator(".pack-picker").click();
  assert.deepEqual(await page.locator(".library-file").evaluateAll(rows => [...new Set(rows.map(r => r.dataset.run))]), [base]);
  assert.equal((await read(page, "/api/runs/" + revised + "/decisions")).items.length, 0);
});
