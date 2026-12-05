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
    await page.locator("#results[open] .result-card").first().waitFor({ timeout: 80000 });
    const data = await report();
    assert.equal(data.analysis_mode, mode);
    assert.equal(data.llm_extraction.calls, mode === "template" ? 0 : 2);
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
