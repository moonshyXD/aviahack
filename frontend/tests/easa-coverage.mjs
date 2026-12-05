import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { chromium } from "playwright-core";

test("Директивы в отчёте открывают физическую страницу из сохранённого PDF", async t => {
  const origin = process.env.LUMO_TEST_URL;
  assert.ok(origin, "Нужен стенд с опубликованным комплектом EASA");
  const browser = await chromium.launch({ executablePath: process.env.LUMO_CHROME });
  t.after(() => browser.close());
  const page = await browser.newPage({ baseURL: origin });
  const current = await page.request.get("/api/corpus/current", { headers: { "X-Analysis-Mode": "template" } });
  assert.equal(current.status(), 200);
  const { run_id: id } = await current.json();
  const api = "/api/runs/" + id;
  const name = "EASA_AD_2025_0173.pdf";
  const report = (await (await page.request.get(api)).json()).report;
  const rows = report.coverage.unprocessed.filter(r => r.source_file === name);
  for (const [section, physical, strings] of [
    ["1", 2, ["Group 1", "Group 2", "Group 3", "Within 6 months", "Table 1"]],
    ["2", 3, ["допустимый способ", "paragraph (1)"]],
    ["3", 3, ["разрешение", "Group 4", "before next flight", "paragraph (1)"]],
  ]) {
    const row = rows.find(r => r.section_id === section);
    assert.equal(row.page, physical);
    for (const s of strings) assert.ok(row.reason.includes(s), row.reason);
  }

  await page.goto("/?run=" + id);
  await page.locator("#choose-template").click();
  const panel = page.locator("#results[open]");
  await panel.getByRole("heading", { name: "Пока нечего сравнивать" }).waitFor();
  assert.equal(await panel.locator("#results-filters").isVisible(), false);
  const upload = panel.getByRole("button", { name: "Загрузить комплект", exact: true });
  assert.equal(await upload.count(), 1);
  assert.equal(await upload.evaluate(button => !!button.closest("footer")), true);
  await upload.click();
  await page.locator("#upload[open]").press("Escape");
  const coverage = panel.locator(".review-details").filter({ has: page.locator(":scope > summary", { hasText: "Требуют проверки" }) });
  await panel.getByText("Подробности сверки", { exact: true }).click();
  await coverage.locator(":scope > summary").click();
  const doc = coverage.locator("summary").filter({ hasText: name }).locator("..").first();
  await doc.waitFor();
  assert.equal(await doc.evaluate(n => n.open), false);
  await doc.locator(":scope > summary").click();
  const clause = doc.locator("li").filter({ has: page.getByText("Пункт 1", { exact: true }) }).first();
  const waiting = page.waitForResponse(r => r.url().endsWith("/" + name + "/text?page=2"));
  await clause.getByRole("button", { name: "Открыть страницу 2" }).click();
  const excerpt = await (await waiting).json();
  assert.equal(excerpt.page, 2);
  assert.ok(excerpt.text.includes(rows.find(r => r.section_id === "1").quote));
  assert.equal(excerpt.sha256, createHash("sha256").update(await (await page.request.get(api + "/files/" + name)).body()).digest("hex"));
  await clause.getByRole("link", { name: "Скачать оригинал" }).waitFor();

  let recalculations = 0;
  await page.route("**" + api + "/coverage", route => { recalculations++; return route.abort(); });
  await page.route("**" + api, async route => {
    const response = await route.fetch();
    const saved = await response.json();
    saved.report.coverage = { unprocessed: [{ source_file: name, section_id: "unverified-document", reason: "Старая причина" }] };
    await route.fulfill({ json: saved });
  });
  await page.reload();
  await panel.getByText("Подробности сверки", { exact: true }).click();
  await coverage.locator(":scope > summary").click();
  await doc.locator(":scope > summary").click();
  await doc.getByText("Документ целиком").waitFor();
  assert.ok((await doc.innerText()).includes("Старая причина"));
  assert.equal(await doc.getByRole("button").count(), 0);
  assert.equal(recalculations, 0);
});
