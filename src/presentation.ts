import type { Change, Diagnostic, Evidence, Finding } from "./agent";
import { action, escapeHtml as e, icon } from "./ui";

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
export function citationLabel(ev: Evidence) {
  const location = ev.role === "effective_date" ? "Дата вступления в силу" : ev.section_id === "@edition" ? "Сведения о редакции" : "Пункт " + ev.section_id;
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
const scoreText = (score: number) =>
  score.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export function originalContext(f: Finding, runId: string) {
  const rows = f.original_context || [];
  if (!rows.length) return "";
  return "<details><summary>Соседние пункты оригинала для проверки</summary>" + rows.map(row =>
    `<button class="cite" data-run="${e(runId)}" data-doc="${e(row.source_file)}" data-section="${e(row.section_id)}">${e(row.source_file)} · п. ${e(row.section_id)}</button><blockquote>${e(row.text)}</blockquote>`
  ).join("") + "</details>";
}
export function advice(f: Finding) {
  const r = f.expert_review;
  if (!r)
    return "<p>Для этой сверки агент не передал оценку участия эксперта. Решение можно принять после проверки цитат.</p>";
  const why: Record<string, string> = {
    conflict_dates: "Сроки расходятся, а действующий срок прямо указан в источнике.",
    verified_match: "Инструкция совпадает с проверенным правилом.",
    insufficient_evidence: "Доступных документов не хватило, чтобы подтвердить требование.",
    wording_interpretation: "Для выбора правки нужно уточнить смысл формулировки.",
  };
  const title = r.required
    ? "Рекомендую передать эксперту"
    : f.verdict === "conflict"
      ? "Рекомендую принять правку"
      : "Правка не требуется";
  return `<div class="review-advice"><h3>${title}</h3><p>${e(why[r.reason_code] || f.reason)}</p>
    <p class="review-score">Насколько нужен эксперт — <strong>${scoreText(r.score)} из 1</strong>. При <strong>${scoreText(r.threshold)}</strong> и выше Lumo рекомендует вторую проверку.</p>
    <details class="score-help"><summary>Как читать эту шкалу?</summary><p>Чем ближе число к 1, тем нужнее участие специалиста. Агент учитывает тип расхождения, применимость правила и наличие подтверждающего документа. Порог и оценка получены при этой сверке.</p></details>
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
export function emptyReport(report: Diagnostic) {
  const coverage = report.coverage;
  const facts = (coverage?.recognized || []).map((fact) => {
    const page = fact.scope_quote.replace(/^Page (\d+) of (\d+)$/, "Страница $1 из $2");
    const location = [fact.source_file || fact.doc_id, "п. " + fact.section_id, page].filter(Boolean).join(" · ");
    return `<section class="evidence-card"><strong>${e(fact.description)}</strong><p>${e(location)}</p>
      ${fact.condition ? "<p>Условие: " + e(fact.condition) + "</p>" : ""}
      <details><summary>Цитата из оригинала</summary><blockquote>${e(fact.quote)}</blockquote></details></section>`;
  });
  const missed = coverage?.unprocessed || [];
  const pageFragment = (r: typeof missed[number]) =>
    r.doc_id?.startsWith("EASA AD ") && /^page-\d+$/.test(r.section_id || "");
  const clauses = missed.filter((r) => !pageFragment(r));
  const pages = missed.filter(pageFragment);
  const items = (values: string[]) => "<ul>" + values.map((value) => "<li>" + e(value) + "</li>").join("") + "</ul>";
  const gaps = clauses.map((r) => [r.source_file, "п. " + (r.section_id || "?"), r.reason].filter(Boolean).join(" · "));
  const notes = pages.map((r) => [r.source_file, r.section_id?.replace("page-", "страница ")].filter(Boolean).join(" · "));
  return comparisonSummary(report) + '<h3>Карточек сравнения: 0</h3><p>' + e(coverage?.empty_reason || "В этом прогоне нет сопоставимых требований.") + '</p>'
    + (facts.length ? '<h3>Что прочитано</h3>' + facts.join("") : "")
    + (coverage?.reconstructed ? "<p>Разбор восстановлен из сохранённых оригиналов на дату этой сверки.</p>" : "")
    + (gaps.length ? "<details open><summary>Неразобранные пункты (" + gaps.length + ")</summary>" + items(gaps) + "</details>" : "")
    + (notes.length ? "<details><summary>Полностраничные фрагменты без отдельного вывода (" + notes.length + ")</summary>" + items(notes) + "</details>" : "")
    + (report.warnings.length ? "<details><summary>Ограничения сверки</summary>" + items(report.warnings) + "</details>" : "");
}

function comparisonSummary(report: Diagnostic) {
  const c = report.comparison;
  if (!c) return "";
  const summary = c.status !== "ready" ? "Корпус не проверен." : report.retrieval?.warnings.length
    ? "Корпус подключён. Поиск выполнен частично." : "Сверка с корпусом выполнена.";
  return "<p>" + summary + " В загрузке: " + c.uploads.length + ", в публикации корпуса: " + c.corpus_files.length + ".</p>";
}

export function diagnostics(report: Diagnostic) {
  const notes = [
    ...report.warnings,
    ...(report.coverage?.unprocessed || []).map((x) =>
      [x.source_file, x.section_id, x.reason].filter(Boolean).join(" · "),
    ),
  ];
  if (report.coverage?.empty_reason) notes.push(report.coverage.empty_reason);
  return comparisonSummary(report) + (notes.length
    ? '<div class="evidence-card"><strong>Ограничения сверки</strong><ul>' +
        notes.map((n) => "<li>" + e(n) + "</li>").join("") +
        "</ul></div>"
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
