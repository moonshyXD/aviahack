// Run this test against a dedicated service connected to the published EASA corpus.
import assert from "node:assert/strict";
import { test } from "node:test";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { chromium } from "playwright-core";

const origin = process.env.LUMO_TEST_URL;
const file = (name, body) => ({ name, mimeType: "text/plain", buffer: Buffer.from(body) });
const amp = (months) => file("AMP.txt", `Инструкция I85
Основание: EASA AD 2024-0053, п. 3
2. Пересмотрите утверждённую AMP в течение ${months} месяцев после вступления директивы в силу. Модель и конфигурация применимы. Ранее AMP не пересматривалась.`);

test("Проверить набор находит внутреннее расхождение и основание в реальном корпусе", async (t) => {
  assert.ok(origin, "Укажите LUMO_TEST_URL отдельного стенда с корпусом sites");
  const browser = await chromium.launch({ executablePath: process.env.LUMO_CHROME });
  t.after(() => browser.close());
  const page = await browser.newPage({ baseURL: origin });
  await page.goto("/");
  await page.locator("#choose-template").click();
  await page.locator('#home [data-action="upload"]').click();
  await page.locator("#upload-files").setInputFiles([
    amp(18), file("правило.txt", "Регламент R55\nВерсия: 1\n1. Объект Вал. Интервал контроля: 6 месяцев."),
    file("инструкция.txt", "Инструкция I57\nВерсия: 1\n1. Объект Вал. Интервал контроля: 12 месяцев. Основание: регламент R55."),
  ]);
  await page.locator("#upload-date").fill("2024-04-01");
  await page.getByRole("button", { name: "Проверить набор" }).click();
  await page.locator('#thread [data-action="full-report"]').last().click({ timeout: 240_000 });
  await page.locator("#results[open] .result-card").first().waitFor({ timeout: 240_000 });
  const run = new URL(page.url()).searchParams.get("run");
  const base = "/api/runs/" + run;
  const exported = await (await page.request.get(base + "/export/json")).json();
  assert.deepEqual(Object.keys(exported), ["findings"]);
  const { report } = await (await page.request.get(base)).json();
  assert.equal(report.comparison.status, "ready", report.comparison.error);
  assert.equal(report.retrieval.dense_model, "bge-m3", report.retrieval.warnings.join(", "));
  const findings = report.findings.filter(f => f.verdict === "conflict");
  assert.ok(findings.some(f => f.evidence.some(e => e.doc_id === "R55")));
  const cross = findings.find(f => f.evidence.some(e => e.doc_id === "EASA AD 2024-0053"));
  assert.ok(cross, JSON.stringify(findings.map(f => f.case_id)));
  const pdf = cross.evidence.find(e => e.source_file.toLowerCase().endsWith(".pdf"));
  assert.ok(report.retrieval.queries.some(q => q.branches["corpus.bge-m3"]?.some(hit => hit[3] === pdf.source_file)));
  const bytes = await (await page.request.get(base + "/files/" + encodeURIComponent(pdf.source_file))).body();
  const ref = report.comparison.corpus_files.find(r => r.key === pdf.source_file);
  assert.equal(createHash("sha256").update(bytes).digest("hex"), ref.sha256);

  const row = page.locator('[data-result-case="' + cross.case_id + '"]');
  await row.locator('[data-review="accepted"]').click();
  await page.locator("#results-status").filter({ hasText: "Решение сохранено на сервере" }).waitFor();
  await page.locator("#report-format").selectOption("json");
  const [download] = await Promise.all([page.waitForEvent("download"), page.locator('[data-review="download"]').click()]);
  const reviewed = JSON.parse(await readFile(await download.path(), "utf8"));
  assert.ok(reviewed.findings.some(row => row.doc_b === "EASA AD 2024-0053" && row.unification.startsWith("Редактор принял правку.")));
  assert.equal(reviewed.findings.length, exported.findings.length);
  const journal = await (await page.request.get(base + "/decisions")).json();
  assert.ok(journal.items.some(event => event.case_id === cross.case_id && event.action === "accepted"));
  await page.locator('#results [data-review="close"]').click();
  await page.locator("#reply").fill("Прочитай страницу 2 оригинала " + pdf.source_file);
  await page.locator("#reply-send").click();
  const original = await (await page.request.get(base + "/files/" + encodeURIComponent(pdf.source_file) + "/text?page=2")).json();
  assert.equal(original.sha256, ref.sha256);
  assert.ok(original.text.trim().length > 100);
  await page.locator("#chat blockquote").filter({ hasText: original.text.trim().slice(0, 40) }).last().waitFor();
  await page.locator("#open-results").click();

  await page.locator("#results-revision").click();
  await page.locator("#replace-file").selectOption("AMP.txt");
  await page.locator("#upload-files").setInputFiles(amp(12));
  await page.getByRole("button", { name: "Показать последствия" }).click();
  await page.getByRole("button", { name: "Сохранить новую редакцию" }).click({ timeout: 240_000 });
  await page.waitForURL(u => u.searchParams.has("run") && u.searchParams.get("run") !== run, { timeout: 240_000 });
  await page.locator('#thread [data-action="full-report"]').last().click();
  await page.locator("#revision-comparison:not([hidden])").waitFor();
  const revised = await (await page.request.get("/api/runs/" + new URL(page.url()).searchParams.get("run"))).json();
  assert.equal(revised.report.comparison.publication, report.comparison.publication);
  assert.ok(revised.report.findings.some(f => f.case_id === cross.case_id && f.verdict === "compatible"));
  const warning = "Поиск corpus.bge-m3 неполон. Проверены явные ссылки и области применения.";
  await page.route("**/api/runs/" + revised.run_id, async route => {
    const response = await route.fetch();
    const run = await response.json();
    run.report.retrieval.warnings = [warning];
    run.report.warnings.push(warning);
    await route.fulfill({ json: run });
  });
  await page.goto("/?run=" + revised.run_id);
  await page.locator("#comparison-summary").filter({ hasText: warning }).waitFor();
  assert.match(await page.locator("#comparison-summary").innerText(), /частично/i);
  console.log("Прогон", run, "редакция", revised.run_id);
});
