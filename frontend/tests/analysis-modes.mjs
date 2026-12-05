import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { chromium } from "playwright-core";

const origin = process.env.LUMO_TEST_URL || "http://127.0.0.1:5188";
let browser;
before(async () => { browser = await chromium.launch({ executablePath: process.env.LUMO_CHROME }); });
after(async () => browser?.close());

test("Первая вкладка запрашивает выбор, отсутствие ключа объяснено, шаблон сохраняется", async t => {
  const page = await browser.newPage({ baseURL: origin, viewport: { width: 390, height: 844 } });
  t.after(() => page.close());
  await page.route("**/api/analysis-modes", route => route.fulfill({ json: { template: true, deepseek: false } }));
  const requests = [];
  page.on("request", r => { if (new URL(r.url()).pathname.startsWith("/api/")) requests.push(r); });
  await page.goto("/");
  await page.getByText("На стенде ещё не настроен ключ.").waitFor();
  assert.equal(await page.locator("#choose-deepseek").isDisabled(), true);
  assert.deepEqual(requests.map(r => new URL(r.url()).pathname), ["/api/analysis-modes"]);
  await page.keyboard.press("Escape");
  assert.equal(await page.locator("#analysis-mode").isVisible(), true);
  await page.locator("#choose-template").click();
  await page.reload();
  await page.locator("#home-change-mode").waitFor();
  assert.equal(await page.locator("#analysis-mode").isVisible(), false);
  assert.equal(await page.locator("#home-change-mode").textContent(), "По шаблону");
  await page.locator("#home-change-mode").click();
  await page.keyboard.press("Escape");
  assert.equal(await page.locator("#analysis-mode").isVisible(), false);
});

test("Чат открывается при входе по ссылке с HTTP-логином", async t => {
  const page = await browser.newPage({ baseURL: origin });
  t.after(() => page.close());
  const entry = new URL("/?chat=1", origin);
  entry.username = "test-reader";
  entry.password = "fixture";
  await page.route("**/api/analysis-modes", route => route.fulfill({ json: { template: true, deepseek: true } }));
  await page.route("**/api/corpus/current", route => route.fulfill({ status: 404, json: {} }));
  await page.goto(entry.href);
  await page.getByText("Ключ стенда подключён.").waitFor({ timeout: 5000 });
  await page.locator("#choose-template").click();
  await page.locator("#thread").getByText("Загрузите документы для сверки").waitFor({ timeout: 5000 });
});

// Opt in only on the isolated stack with the synthetic provider response.
test("Один комплект через оба режима, затем предпросмотр и публикация редакции", {
  skip: process.env.LUMO_MOCK_DEEPSEEK !== "1", timeout: 240_000,
}, async t => {
  const page = await browser.newPage({ baseURL: origin });
  t.after(() => page.close());
  const checks = [];
  page.on("request", req => {
    if (req.method() === "POST") checks.push([new URL(req.url()).pathname, req.headers()["x-analysis-mode"]]);
  });
  const doc = (name, header, days) => ({ name, mimeType: "text/plain", buffer: Buffer.from(header +
    "\n1. После приёмки заявки балансировка ротора укладывается в верхний предел " + days + " суток.") });
  const rule = doc("r.txt", "Регламент R901", 3);
  const target = days => doc("i.txt", "Инструкция I901\nОснование: регламент R901", days);
  const runId = () => new URL(page.url()).searchParams.get("run");
  async function report() { return (await (await page.request.get("/api/runs/" + runId())).json()).report; }
  await page.goto("/");
  for (const mode of ["template", "deepseek"]) {
    if (mode === "deepseek") {
      await page.goto("/");
      await page.locator("#home-change-mode").click();
    }
    await page.locator("#choose-" + mode).click();
    await page.getByRole("button", { name: "Загрузить свой комплект" }).click();
    await page.locator("#upload-files").setInputFiles([rule, target(4)]);
    await page.locator("#upload-date").fill("2026-12-05");
    await page.locator("#upload-submit").click();
    await page.locator('#thread [data-action="full-report"]').last().click({ timeout: 80000 });
    await page.locator("#results[open] .result-card").first().waitFor({ timeout: 80000 });
    const data = await report();
    assert.equal(data.analysis_mode, mode);
    if (mode === "template") assert.equal(data.llm_extraction.calls, 0);
    else {
      assert.ok(data.llm_extraction.calls >= 2 && data.llm_extraction.calls <= 12);
      const verified = data.llm_extraction.verified.map(item => item.document);
      assert.ok(["R901", "I901"].every(doc => verified.includes(doc)));
    }
    assert.equal(data.findings[0].verdict, mode === "template" ? "needs_expert" : "conflict");
  }
  const base = runId();
  await page.locator("#results-revision").click();
  await page.locator("#replace-file").selectOption("i.txt");
  await page.locator("#upload-files").setInputFiles(target(3));
  await page.getByRole("button", { name: "Показать последствия" }).click();
  await page.getByRole("button", { name: "Сохранить новую редакцию" }).click();
  await page.waitForURL(u => u.searchParams.has("run") && u.searchParams.get("run") !== base);
  const revised = await report();
  assert.equal(revised.analysis_mode, "deepseek");
  assert.equal(revised.findings[0].verdict, "compatible");
  assert.deepEqual(checks.filter(([p]) => p.endsWith("/sets")).map(x => x[1]), ["template", "deepseek"]);
  for (const end of ["/revision-preview", "/revisions"])
    assert.ok(checks.some(([p,m]) => p.endsWith(end) && m === "deepseek"));
});

test("Старый выбор Lumo восстанавливается как шаблон. Маскот сопровождает загрузку в обоих режимах", async t => {
  const page = await browser.newPage({ baseURL: origin, viewport: { width: 390, height: 844 }, reducedMotion: "no-preference" });
  t.after(() => page.close());
  await page.route("**/api/analysis-modes", route => route.fulfill({ json: { deepseek: true } }));
  let pending;
  await page.route("**/api/sets", route => {
    if (route.request().method() === "POST") {
      pending = route;
      return;
    }
    return route.continue();
  });
  await page.goto("/");
  assert.equal(await page.locator("#analysis-mode .mode-options button").count(), 2);
  await page.evaluate(() => sessionStorage.setItem("lumo-analysis-mode", "lumo"));
  await page.reload();
  await page.locator("#home-change-mode").waitFor();
  assert.equal(await page.locator("#home-change-mode").textContent(), "По шаблону");
  assert.equal(await page.evaluate(() => sessionStorage.getItem("lumo-analysis-mode")), "template");
  const orbit = page.locator(".upload-orbit");
  for (const choice of ["template", "deepseek"]) {
    if (choice === "deepseek") {
      await page.locator("#home-change-mode").click();
      await page.locator("#choose-deepseek").click();
    }
    await page.getByRole("button", { name: "Загрузить свой комплект" }).click();
    assert.equal(await orbit.isVisible(), false);
    await page.locator("#upload-files").setInputFiles({
      name: choice + ".txt", mimeType: "text/plain", buffer: Buffer.from("Регламент R55"),
    });
    const post = page.waitForRequest(r => r.method() === "POST" && new URL(r.url()).pathname === "/api/sets");
    await page.locator("#upload-submit").click();
    const request = await post;
    assert.equal(request.headers()["x-analysis-mode"], choice);
    assert.equal(await orbit.isVisible(), true);
    const runner = orbit.locator(".upload-runner");
    const start = await runner.boundingBox();
    assert.ok(start);
    await page.waitForFunction(({ x, y }) => {
      const current = document.querySelector(".upload-runner").getBoundingClientRect();
      return Math.hypot(current.x - x, current.y - y) > 10;
    }, start);
    await page.emulateMedia({ reducedMotion: "reduce" });
    assert.equal(await runner.isVisible(), true);
    assert.equal(await runner.evaluate(el => el.getAnimations({ subtree: true }).length), 0);
    await page.emulateMedia({ reducedMotion: "no-preference" });
    assert.equal(pending.request().url(), request.url());
    await pending.fulfill({ status: 503, json: { error: "Сверка временно недоступна" } });
    await page.getByRole("button", { name: "Повторить сверку" }).waitFor();
    assert.equal(await orbit.isVisible(), false);
    await page.locator("#close-upload").click();
  }
});
