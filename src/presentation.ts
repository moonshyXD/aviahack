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
  return `<span class="icon" aria-hidden="true">${icon("file")}</span><span class="cite-label"><strong>${e(docTitle(ev.doc_id))}</strong><span>Пункт ${e(ev.section_id)} · Редакция ${e(ev.version)}</span></span>`;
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
  return `<section class="evidence-card redline-card" tabindex="-1" data-case="${e(f.case_id)}"><small>${e(heading)}</small>${value}<p>${e(explainFinding(f))}</p>${sourceButtons(runId, f.evidence)}</section>`;
}
export function diagnostics(report: Diagnostic) {
  const notes = [
    ...report.warnings,
    ...(report.coverage?.unprocessed || []).map((x) =>
      [x.source_file, x.section_id, x.reason].filter(Boolean).join(" · "),
    ),
  ];
  if (report.coverage?.empty_reason) notes.push(report.coverage.empty_reason);
  return notes.length
    ? '<div class="evidence-card"><strong>Ограничения сверки</strong><ul>' +
        notes.map((n) => "<li>" + e(n) + "</li>").join("") +
        "</ul></div>"
    : "";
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
