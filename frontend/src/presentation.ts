import type { Change, Diagnostic, Evidence, Finding } from "./agent";
import { action, escapeHtml as e, icon, termHelp } from "./ui";

export function docTitle(id: string) {
  const kind: Record<string, string> = { D: "Инструкция", R: "Регламент", P: "Приложение" };
  return kind[id[0]] ? kind[id[0]] + " " + id : id;
}
export function months(value: number) {
  const word = new Intl.PluralRules("ru").select(value);
  return value + " " + (word === "one" ? "месяц" : word === "few" ? "месяца" : "месяцев");
}
export function target(f: Finding) {
  return f.evidence.find((item) => item.role === "target_instruction");
}
export function findingAddress(f: Finding) {
  const instruction = target(f);
  if (instruction) return docTitle(instruction.doc_id) + " · пункт " + instruction.section_id;
  return f.evidence.map((item) => item.doc_id + " · п. " + item.section_id).join(" / ") || f.case_id;
}
export function originalPage(ev: Evidence) {
  return /^Page ([1-9]\d*) of [1-9]\d*$/.exec(ev.scope_quote || "")?.[1];
}
export function citationLocation(ev: Evidence) {
  const page = /^(document-scope|applicability)-page-(\d+)$/.exec(ev.section_id);
  if (page) return (page[1] === "applicability" ? "Применимость" : "Область действия") + " · стр. " + page[2];
  const location = ev.section_id === "heading" ? "Сведения о документе" : ev.role === "effective_date" ? "Дата вступления в силу" : ev.section_id === "@edition" ? "Сведения о редакции" : "Пункт " + ev.section_id;
  const physical = originalPage(ev);
  return physical ? location + " · стр. " + physical : location;
}
export function citationLabel(ev: Evidence) {
  const location = citationLocation(ev);
  return `<span class="icon" aria-hidden="true">${icon("file")}</span><span class="cite-label"><strong>${e(docTitle(ev.doc_id))}</strong><span>${e(location)} · Редакция ${e(ev.version)}</span></span>`;
}
export function sourceButtons(runId: string, evidence: Evidence[]) {
  return (
    '<div class="citations">' +
    evidence
      .map(
        (ev) =>
          `<button class="cite" data-run="${e(runId)}" data-doc="${e(ev.source_file || ev.doc_id)}" data-section="${e(ev.section_id)}" data-version="${e(ev.version)}">${citationLabel(ev)}</button>`,
      )
      .join("") +
    "</div>"
  );
}
const scoreText = (score: number, maximum = 1) =>
  (score * 100 / maximum).toLocaleString("ru-RU", { maximumFractionDigits: maximum === 1 ? 8 : 0 });
export function originalContext(f: Finding, runId: string) {
  const rows = f.original_context || [];
  if (!rows.length) return "";
  return "<details><summary>Соседние пункты оригинала для проверки</summary>" + rows.map(row =>
    `<button class="cite" data-run="${e(runId)}" data-doc="${e(row.source_file)}" data-section="${e(row.section_id)}">${e(row.source_file)} · п. ${e(row.section_id)}</button><blockquote>${e(row.text)}</blockquote>`
  ).join("") + "</details>";
}
function reviewReason(f: Finding) {
  const why: Record<string, string> = {
    conflict_dates: "Сроки расходятся, а действующий срок прямо указан в источнике.",
    verified_match: "Инструкция совпадает с проверенным правилом.",
    insufficient_evidence: "Доступных документов не хватило, чтобы подтвердить требование.",
    wording_interpretation: "Для выбора правки нужно уточнить смысл формулировки.",
  };
  return why[f.expert_review?.reason_code || ""] || f.reason;
}
export function expertScoreHelp(f: Finding, label = "Скор участия эксперта") {
  const review = f.expert_review;
  if (!review) return termHelp(label, "Нет оценки", "В этой сверке балл и порог не сохранены. Пункт можно проверить по цитатам.");
  let calculation = "В отчёте сохранён итоговый балл.";
  if (review.reason_code === "verified_match") {
    calculation = "Совпадение подтверждено, поэтому балл равен нулю.";
  } else if (review.base_score != null && review.uncertainty_minimum != null) {
    calculation = `За тип расхождения — ${scoreText(review.base_score, review.scale_max)}, минимум при неопределённости — ${scoreText(review.uncertainty_minimum, review.scale_max)}. Берём большее значение.`;
  }
  if (review.scale_max != null && review.scale_max !== 1) {
    calculation += ` Исходный балл ${review.score.toLocaleString("ru-RU", { maximumFractionDigits: 8 })} из ${review.scale_max.toLocaleString("ru-RU")} переводим на шкалу 0–100.`;
  }
  return termHelp(label, scoreText(review.score, review.scale_max) + " из 100",
    calculation + " " + reviewReason(f) + " Граница очереди эксперта по правилам этой сверки — "
    + scoreText(review.threshold, review.scale_max) + " из 100 включительно. Балл показывает, насколько нужна проверка специалиста.");
}
export function advice(f: Finding) {
  const r = f.expert_review;
  if (!r) return "<p>Для этой сверки агент не передал оценку участия эксперта.</p>" + expertScoreHelp(f);
  const title = r.required
    ? "Рекомендую передать эксперту"
    : f.verdict === "conflict"
      ? "Рекомендую принять правку"
      : "Правка не требуется";
  return `<div class="review-advice"><h3>${title}</h3><p>${e(reviewReason(f))}</p>
    ${expertScoreHelp(f)}
    ${r.required && r.question ? "<p>Вопрос эксперту: " + e(r.question) + "</p>" : ""}</div>`;
}
export function verdictText(f: Finding) {
  if (f.verdict === "needs_expert") return "Нужно уточнение эксперта";
  if (f.verdict === "compatible") return "Оставить как есть";
  if (f.verdict === "conflict" && f.recommended_months != null)
    return "Указать " + months(f.recommended_months);
  return f.verdict === "conflict" ? "Требуется правка" : "Проверить пункт";
}
export function explainFinding(f: Finding) {
  if (f.type === "revision") return f.reason;
  const basis = f.evidence.find((ev) => ev.role === "exception");
  if (basis && (f.verdict === "conflict" || f.verdict === "compatible")) {
    const source = `Пункт ${basis.section_id} приложения ${basis.doc_id} (ред. ${basis.version})`;
    if (f.verdict === "conflict" && f.recommended_months != null) {
      return `${source} устанавливает для этой версии изделия интервал ${months(f.recommended_months)}. По этому пункту Lumo предлагает исправить срок в инструкции.`;
    }
    if (f.verdict === "compatible") return `${source} подтверждает срок из инструкции. Его можно оставить.`;
  }
  const exactInterval = /^В инструкции = (\d+(?:[.,]\d+)?) мес\., применимое требование задаёт = (\d+(?:[.,]\d+)?) мес\.$/.exec(f.reason);
  const rule = f.evidence.find(ev => ev.role === "general_requirement");
  if (exactInterval && rule && f.verdict === "conflict") {
    const current = months(Number(exactInterval[1].replace(",", ".")));
    const required = months(Number(exactInterval[2].replace(",", ".")));
    return `В инструкции указан срок ${current}. По документу «${docTitle(rule.doc_id)}» — ${required}.`;
  }
  const missing = f.reason.match(/^Уточните основание:\s*(P\d+)$/i)?.[1];
  if (missing && f.verdict === "needs_expert") {
    return `Для проверки срока нужно приложение ${missing}. Его нет в комплекте. Эксперт сможет подтвердить срок, когда получит этот документ.`;
  }
  return f.reason;
}
function instructionInterval(f: Finding) {
  const amount = target(f)?.quote.match(/(\d+(?:[.,]\d+)?)\s+месяц/i)?.[1];
  return amount === undefined ? undefined : months(Number(amount.replace(",", ".")));
}

export function relatedFinding(f: Finding, runId: string) {
  const instruction = target(f);
  const interval = instructionInterval(f);
  const verified = f.verdict === "compatible" && !f.expert_review?.required && instruction && interval;
  const section = instruction ? "Пункт " + instruction.section_id : findingAddress(f);
  const summary = verified
    ? `В пункте ${instruction.section_id} срок верный — ${interval}`
    : `${section} · ${verdictText(f)}`;
  const content = verified
    ? `<p>${e(explainFinding(f))}</p>${sourceButtons(runId, f.evidence)}`
    : findingCard(f, runId);
  return `<details class="related-finding"><summary>${e(summary)}</summary>${content}</details>`;
}

export function findingCard(f: Finding, runId: string) {
  const old = instructionInterval(f);
  const heading = findingAddress(f);
  const value =
    f.verdict === "conflict" && old && f.recommended_months != null
      ? `<dl class="redline-values"><div><dt>Сейчас в инструкции</dt><dd>${e(old)}</dd></div><div class="new-value"><dt>Как должно быть</dt><dd>${e(months(f.recommended_months))}</dd></div></dl>`
      : '<div class="verdict">' + e(verdictText(f)) + "</div>";
  return `<section class="evidence-card redline-card" tabindex="-1" data-case="${e(f.case_id)}"><small>${e(heading)}</small>${value}<p>${e(explainFinding(f))}</p>${sourceButtons(runId, f.evidence)}${originalContext(f, runId)}</section>`;
}
export function documentCoverage(report: Diagnostic, runId?: string) {
  const coverage = report.coverage;
  if (!coverage) return "";
  type Row = typeof coverage.unprocessed[number];
  const documents = new Map<string, { issues: Row[]; context: Row[] }>();
  let issueCount = 0;
  function add(row: Row, context: boolean) {
    const name = row.source_file || row.doc_id || "Документ";
    const group = documents.get(name) || { issues: [], context: [] };
    (context ? group.context : group.issues).push(row);
    if (!context) issueCount++;
    documents.set(name, group);
  }
  for (const row of coverage.unprocessed) {
    const oldPage = !coverage.context_pages && row.doc_id?.startsWith("EASA AD ") && /^page-\d+$/.test(row.section_id || "");
    add(row, Boolean(oldPage));
  }
  for (const row of coverage.context_pages || []) add(row, true);
  if (!documents.size) return "";

  function item(row: Row) {
    const id = row.section_id;
    const location = id === "unverified-document" || !id ? "Документ целиком"
      : /^page-\d+$/.test(id) ? "Страница " + id.slice(5) : "Пункт " + id;
    const link = row.page && runId && row.source_file
      ? `<button type="button" class="coverage-page" data-coverage-page="${row.page}" data-file="${e(row.source_file)}" data-source-run="${e(runId)}"><span class="icon" aria-hidden="true">${icon("file")}</span>Открыть страницу ${row.page}</button><div aria-live="polite"></div>` : "";
    const quote = row.quote ? `<details class="fold-control clause-quote"><summary>Цитата из пункта</summary><blockquote>${e(row.quote)}</blockquote></details>` : "";
    const model = (row.model_quotes || []).map(q => `<blockquote>${e(q)}</blockquote>`).join("");
    return `<li><strong>${e(location)}</strong> · ${e(row.reason)}${quote}${model ? "<p>Фрагменты, выделенные моделью</p>" + model : ""}${link}</li>`;
  }
  const groups = Array.from(documents, ([name, group]) => {
    const context = group.context.length ? `<details><summary>Страницы для контекста (${group.context.length})</summary><ul>${group.context.map(item).join("")}</ul></details>` : "";
    const count = group.issues.length;
    return `<details class="coverage-file"><summary><span class="file-name">${e(name)}</span>
      <span class="coverage-count"><span class="sr-only">Требуют проверки: </span>${count}</span></summary>
      ${count ? "<ul>" + group.issues.map(item).join("") + "</ul>" : ""}${context}</details>`;
  });
  return `<details class="review-details coverage-panel"><summary class="coverage-heading">
    <strong>${issueCount ? "Требуют проверки" : "Страницы для контекста"}</strong>
    ${issueCount ? `<span class="coverage-count">${issueCount}</span>` : ""}</summary>
    ${groups.join("")}</details>`;
}

let emptyReportSequence = 0;

function coverageWarning(message: string) {
  const expiry = /^(.+?): выбранная редакция прекратила действие (\d{4})-(\d{2})-(\d{2})\.?$/u.exec(message);
  if (!expiry) return `<li>${e(message)}</li>`;
  const [, title, year, month, day] = expiry;
  return `<li><strong>${e(title)}</strong><span>Редакция прекратила действие <time datetime="${year}-${month}-${day}">${day}.${month}.${year}</time></span></li>`;
}

export function emptyComparisonMessage(report: Diagnostic) {
  const skipped = report.warnings.filter(warning => warning.startsWith("Пропущен файл "));
  if (skipped.length) return { title: "Сверка неполная", text: skipped.join(" "), incomplete: true };

  const issue = report.coverage?.unprocessed[0];
  if (issue) {
    const source = issue.source_file || issue.doc_id;
    const location = [source, issue.page ? `стр. ${issue.page}` : issue.section_id && `п. ${issue.section_id}`]
      .filter(Boolean).join(", ");
    return { title: "Пока нечего сравнивать", text: [location, issue.reason].filter(Boolean).join(". "), incomplete: true };
  }
  const reason = report.coverage?.empty_reason;
  const text = !reason || reason.startsWith("Нет проверяемых инструкций или сопоставимых норм")
    ? "Добавьте инструкцию или второй документ с требованием к той же операции." : reason;
  return { title: "Пока нечего сравнивать", text, incomplete: false };
}

export function emptyReport(report: Diagnostic, runId: string, view: "chat" | "report") {
  const coverage = report.coverage;
  const facts = (coverage?.recognized || []).map((fact) => {
    const page = fact.scope_quote.replace(/^Page (\d+) of (\d+)$/, "Страница $1 из $2");
    const location = [fact.source_file || fact.doc_id, "п. " + fact.section_id, page].filter(Boolean).join(" · ");
    return `<article class="recognized-fact"><h4>${e(fact.description)}</h4><p class="fact-location">${e(location)}</p>
      ${fact.condition ? `<p class="fact-condition"><strong>Условие</strong><span>${e(fact.condition)}</span></p>` : ""}
      <details class="fold-control fact-quote"><summary>Цитата из оригинала</summary><blockquote>${e(fact.quote)}</blockquote></details></article>`;
  });
  const message = emptyComparisonMessage(report);
  const details = (facts.length ? `<details class="coverage-panel"><summary class="coverage-heading"><strong>Что удалось прочитать</strong><span class="coverage-count">${facts.length}</span></summary>
    <div class="recognized-facts">${facts.join("")}</div></details>` : "")
    + documentCoverage(report, runId)
    + (coverage?.reconstructed || report.warnings.length ? `<details class="coverage-panel"><summary class="coverage-heading"><strong>О проверке</strong></summary>
      ${coverage?.reconstructed ? "<p>Разбор восстановлен из сохранённых оригиналов на дату этой сверки.</p>" : ""}
      ${report.warnings.length ? `<ul class="coverage-notes" role="list">${report.warnings.map(coverageWarning).join("")}</ul>` : ""}</details>` : "");
  const id = "empty-report-details-" + ++emptyReportSequence;
  const upload = view === "chat" && !message.incomplete ? action("upload", "Загрузить комплект") : "";
  const toggle = details ? `<button type="button" class="empty-toggle" data-empty-details="${id}" aria-controls="${id}" aria-expanded="false">Подробности сверки</button>` : "";
  return `<section class="empty-comparison"><h3>${e(message.title)}</h3><p>${e(message.text)}</p>
    ${upload || toggle ? `<div class="empty-actions">${upload}${toggle}</div>` : ""}
    ${details ? `<div class="empty-breakdown" id="${id}" hidden>${details}</div>` : ""}</section>`;
}

export function comparisonNotice(report: Diagnostic) {
  const comparison = report.comparison;
  if (!comparison) return "";
  const warnings = [...new Set([...(report.retrieval?.warnings || []), ...report.warnings.filter(w => /e5|bm25|корпус|индекс/i.test(w))])];
  if (comparison.status === "ready" && !warnings.length) return "";
  const label = comparison.status !== "ready" ? "Сверены только загруженные файлы." : "Поиск по корпусу выполнен частично.";
  return warnings.length ? `<details class="fold-control"><summary>${label}</summary><ul>${warnings.map(w => "<li>" + e(w) + "</li>").join("")}</ul></details>` : "<p>" + label + "</p>";
}

export function diagnostics(report: Diagnostic, runId?: string) {
  const notes = report.warnings.filter(w => !report.comparison || !/e5|bm25|корпус|индекс/i.test(w));
  if (report.coverage?.empty_reason) notes.push(report.coverage.empty_reason);
  return comparisonNotice(report) + documentCoverage(report, runId) + (notes.length
    ? '<details class="fold-control"><summary>Ограничения сверки</summary><ul>' +
        notes.map((n) => "<li>" + e(n) + "</li>").join("") +
        "</ul></details>"
    : "");
}
export function changeSummary(c: Change) {
  const before = c.before ? verdictText(c.before) : "Пункта не было";
  const after = c.after ? verdictText(c.after) : "Пункт снят";
  return `<p><strong>${e(c.case_id)}</strong> · ${e(before)} → ${e(after)}</p>`;
}
export function choices(f: Finding) {
  const accept = f.verdict === "conflict" && !f.expert_review?.required;
  return (
    '<div class="actions decision-actions">' +
    (accept ? action("accept", "Принять правку", true) : "") +
    action("refer", "Передать эксперту", !accept) +
    "</div>"
  );
}
