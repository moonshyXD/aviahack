import { types, severities, findingTerms } from "./finding-terms";
import { openUpload } from "./upload";
import * as api from "./agent";
import { decisionLabels, prepareDecision, reviewWording, saveDecision } from "./editorial";
import { highlightedQuote, highlightedProposal, wordingDiff } from "./highlight";
import { citationLocation, changeSummary, documentCoverage, emptyReport, docTitle, explainFinding, findingAddress, expertScoreHelp, comparisonNotice, target } from "./presentation";
import { escapeHtml as e, icon, select } from "./ui";

const panel = select<HTMLDialogElement>("#results");
const desktopReport = matchMedia("(min-width: 1000px)");
const list = select("#results-list"),
  status = select("#results-status");
const typeFilter = select<HTMLSelectElement>("#result-type"),
  severityFilter = select<HTMLSelectElement>("#result-severity");
const dateTime = new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeStyle: "medium" });
let active: api.Snapshot | undefined,
  tab: "findings" | "history" | "questions" = "findings";
let owner: AbortController | undefined,
  busy = false,
  journalReady = false;
let focusedCase: string | undefined;
let editing: string | undefined, pending: api.DecisionRequest | undefined;
let editingPrevious: string | null = null;
let onSaved: (run: api.Snapshot, event: api.DecisionEvent) => void;
let onSource: (run: api.Snapshot, evidence: api.Evidence, caseId: string) => void;

function options(rows: string[], labels: Record<string, string>, all: string) {
  return (
    '<option value="">' +
    all +
    "</option>" +
    Array.from(new Set(rows))
      .sort()
      .map((key) => '<option value="' + e(key) + '">' + e(labels[key] || key) + "</option>")
      .join("")
  );
}
function toolsFor(c: api.EditorialCase, last: api.DecisionAction | undefined, draft: boolean) {
  const caseId = e(c.case_id);
  const votes = (["accepted", "rejected"] as const).filter(action => c.actions.includes(action)).map(action => {
    const label = action === "accepted" ? "Принять правку" : "Отклонить правку";
    const selected = action === last;
    return `<button type="button" class="reaction" data-review="${action}" data-case="${caseId}"
      aria-label="${label}" title="${label}" aria-pressed="${selected}"${selected || draft ? " disabled" : ""}>${icon("thumb")}</button>`;
  }).join("");
  const edit = c.actions.includes("modified")
    ? `<button type="button" class="edit-decision" aria-label="Редактировать правку" title="Редактировать правку" data-review="modified" data-case="${caseId}" aria-expanded="${draft}">${icon("pencil")}</button>` : "";
  const referred = last === "referred";
  const refer = c.actions.includes("referred")
    ? `<button type="button" class="refer-decision" data-review="${referred ? "open-question" : "referred"}" data-case="${caseId}"${draft ? " disabled" : ""}>${icon("chat")}${referred ? "Открыть вопрос" : "Передать эксперту"}</button>` : "";
  const pair = votes ? `<div class="reaction-pair" role="group" aria-label="Решение по правке">${votes}</div>` : "";
  return `<div class="finding-actions review-controls">
    ${pair}${edit || refer ? `<div class="review-primary">${edit}${refer}</div>` : ""}
  </div>`;
}

function wordingForm(c: api.EditorialCase, wording: string) {
  return `<form class="wording-form" data-case="${e(c.case_id)}">
    <label>Ваша формулировка<textarea name="wording" rows="3" maxlength="16000" required>${e(wording)}</textarea></label>
    <div class="finding-actions">
      <button type="submit" class="decision-accepted">Сохранить</button>
      <button type="button" data-review="cancel">Отмена</button>
    </div></form>`;
}

function evidenceLinks(f: api.Finding) {
  if (!f.evidence.length) return "";
  const documents = new Map<string, number[]>();
  f.evidence.forEach((source, index) => {
    const key = JSON.stringify([source.source_file || source.doc_id, source.version]);
    const indices = documents.get(key);
    if (indices) indices.push(index);
    else documents.set(key, [index]);
  });
  const rows = Array.from(documents.values(), indices => {
    const source = f.evidence[indices[0]];
    const title = e(docTitle(source.doc_id));
    const version = source.version ? ` · Редакция ${e(source.version)}` : "";
    const multiple = indices.length > 1;
    const buttons = indices.map(index => {
      const location = e(citationLocation(f.evidence[index]));
      return `<button type="button" class="source-row" data-review="source" data-case="${e(f.case_id)}" data-index="${index}"
        aria-label="${title} · ${location}${version}">
        ${multiple ? location : `<strong>${title}</strong><span>${location}${version}</span>`}
      </button>`;
    }).join("");
    return multiple ? `<details class="coverage-file"><summary><span class="file-name">${title}${version}</span>
      <span class="coverage-count"><span class="sr-only">Ссылок: </span>${indices.length}</span></summary>${buttons}</details>` : buttons;
  });
  return `<details class="coverage-panel result-sources"><summary class="coverage-heading"><strong>Документы</strong>
    <span class="coverage-count">${documents.size}</span></summary>${rows.join("")}</details>`;
}

function findingRow(run: api.Snapshot, f: api.Finding) {
  const c = run.journal.cases.find((item) => item.case_id === f.case_id);
  const last = api.lastDecision(run, f.case_id);
  const source = target(f) || f.evidence[0];
  const address = findingAddress(f);
  const basis = focusedCase && (f.evidence.find(ev => ev.role === "exception") ||
    f.evidence.find(ev => ev.role === "general_requirement"));
  const evidence = evidenceLinks(f);
  const reason = `<p class="case-reason">${e(explainFinding(f))}</p>`;
  const editable = c && c.actions.length > 0 && run.journal.head_id === run.run_id && journalReady;
  const draft = Boolean(editable && c.actions.includes("modified") && editing === f.case_id);
  const quote = source ? `<div class="quote-block"><span>В документе</span><blockquote>${highlightedQuote(source.quote, source, f)}</blockquote></div>` : "";
  const wording = c && reviewWording(run, c);
  const proposal = wording?.text && f.verdict === "conflict" ? `<div class="proposed-wording"><span>${wording.label}</span><p>${highlightedProposal(wording.text, f.type)}</p></div>` : "";
  const question = f.expert_review?.required && f.expert_review.question;
  return `<article class="result-card" data-result-case="${e(f.case_id)}">
    <header class="finding-header"><h3>${e(address)}</h3>
    <details class="fold-control finding-details"><summary>Подробности</summary>
      ${findingTerms(f, false)}
      ${proposal || question ? reason : ""}
      ${proposal ? "" : quote}
      ${basis && basis !== source ? `<div class="quote-block case-basis"><span>${e(docTitle(basis.doc_id))} · пункт ${e(basis.section_id)}</span><blockquote>${highlightedQuote(basis.quote, basis, f)}</blockquote></div>` : ""}
      ${proposal && question ? '<p>' + e(question) + '</p>' : ""}
      ${evidence || ""}</details></header>
    ${proposal ? quote + proposal : question ? '<p class="expert-question">' + e(question) + '</p>' : reason}
    ${expertScoreHelp(f)}
    ${last ? `<p class="saved-choice"><strong>${e(decisionLabels[last.action])}</strong></p>` : ""}
    ${editable ? toolsFor(c, last?.action, draft) : ""}
    ${c && wording && draft ? wordingForm(c, wording.text) : ""}</article>`;
}

function questionRow(run: api.Snapshot, item: api.DecisionEvent) {
  const finding = run.report.findings.find(f => f.case_id === item.case_id);
  const c = run.journal.cases.find(c => c.case_id === item.case_id);
  const wording = c && reviewWording(run, c, item.id);
  const evidence = finding && evidenceLinks(finding);
  return `<article class="journal-row" data-question-case="${e(item.case_id)}" tabindex="-1">
    <h3>${e(docTitle(item.doc_id))} · пункт ${e(item.section_id)}</h3>
    <p>${e(item.question || "Текст вопроса не сохранён.")}</p>
    <details class="fold-control question-details"><summary>Подробности</summary>
      <div class="question-context">
      ${item.original_text ? `<div class="quote-block"><span>В документе</span><blockquote>${e(item.original_text)}</blockquote></div>` : ""}
      ${wording?.text ? `<div class="proposed-wording"><span>${wording.label}</span><p>${e(wording.text)}</p></div>` : ""}
      ${finding ? `<p>${e(explainFinding(finding))}</p>` : ""}
      ${evidence || ""}
      </div>
    </details></article>`;
}

function historyRows(items: api.DecisionEvent[]) {
  const changes = new Map<string, string>();
  const rows = items.map(item => {
    const previousChange = changes.get(item.case_id);
    if (item.before_text !== item.after_text) changes.set(item.case_id, item.id);
    return historyRow(item, previousChange);
  });
  return rows.reverse().join("");
}
function historyRow(item: api.DecisionEvent, previousChange?: string) {
  const author = item.editor.trim();
  const changed = item.before_text !== item.after_text;
  const previous = previousChange
    ? `<button type="button" class="history-jump" data-review="previous-change" data-event="${e(previousChange)}">Показать последнюю правку</button>` : "";
  const content = changed
    ? `<details class="fold-control" data-wording-diff><summary>Что изменилось</summary><dl>
        <dt>До решения</dt><dd>${e(item.before_text)}</dd><dt>После решения</dt><dd>${e(item.after_text)}</dd></dl></details>`
    : `<p>${item.action === "accepted" ? "Формулировка принята без изменений." : "Формулировка не изменилась."}</p>${previous}`;
  return `<article class="journal-row" data-history-event="${e(item.id)}">
    <div class="event-meta"><time datetime="${e(item.created_at)}">${e(dateTime.format(new Date(item.created_at)))}</time>
      ${author && author.toLowerCase() !== "editor" ? `<span>${e(author)}</span>` : ""}</div>
    <h3>${e(decisionLabels[item.action])}</h3>
    <p>${e(docTitle(item.doc_id))} · пункт ${e(item.section_id)} · редакция ${e(item.version)}</p>
    ${item.question ? "<p>" + e(item.question) + "</p>" : ""}${content}</article>`;
}
function render() {
  const run = active;
  if (!run) return;
  const empty = tab === "findings" && !run.report.findings.length;
  panel.classList.toggle("empty-findings", empty);
  select("#results-filters").hidden = empty || tab !== "findings";
  for (const button of panel.querySelectorAll<HTMLButtonElement>(".results-tabs button"))
    button.setAttribute("aria-pressed", String(button.dataset.review === tab));
  list.dataset.tab = tab;
  const notice = select<HTMLElement>("#comparison-summary");
  notice.hidden = tab !== "findings" || !notice.hasChildNodes();
  const findings = run.report.findings;
  const index = focusedCase ? findings.findIndex(f => f.case_id === focusedCase) : -1;
  panel.classList.toggle("single-case", index >= 0);
  select("#results-title").textContent = index >= 0 ? "Разбор пункта" : "Результаты сверки";
  select("#case-navigation").hidden = index < 0;
  select("#case-question").hidden = index < 0 || Boolean(editing);
  if (index >= 0) {
    select("#case-position").textContent = `Пункт ${index + 1} из ${findings.length}`;
    select<HTMLButtonElement>('[data-review="previous-case"]').disabled = index === 0 || Boolean(editing);
    select<HTMLButtonElement>('[data-review="next-case"]').disabled = index === findings.length - 1 || Boolean(editing);
    select<HTMLButtonElement>('[data-review="all-cases"]').disabled = Boolean(editing);
    list.innerHTML = findingRow(run, findings[index]);
    status.textContent = "";
  } else if (tab === "questions") {
    const questions = run.journal.items.filter(item => item.action === "referred").reverse();
    list.innerHTML = questions.length ? questions.map(item => questionRow(run, item)).join("") : '<section class="empty-comparison"><h3>Вопросов эксперту пока нет</h3><p>Чтобы сохранить вопрос, выберите «Передать эксперту» у нужного пункта.</p></section>';
    status.textContent = "";
  } else if (tab === "history") {
    list.innerHTML = run.journal.items.length
      ? historyRows(run.journal.items)
      : '<section class="empty-comparison"><h3>Решений пока нет</h3><p>Здесь появится ваше первое решение по пункту сверки.</p></section>';
    status.textContent = "";
  } else {
    const rows = run.report.findings.filter(
      (f) =>
        (!typeFilter.value || typeFilter.value === f.type) &&
        (!severityFilter.value || severityFilter.value === f.severity),
    );
    list.innerHTML = rows.length
      ? rows.map((f) => findingRow(run, f)).join("")
      : run.report.findings.length
        ? '<p class="results-empty">Нет пунктов с таким сочетанием фильтров.</p><button type="button" data-review="clear">Сбросить фильтры</button>'
        : emptyReport(run.report, run.run_id, "report");
    if (run.report.findings.length) list.insertAdjacentHTML("beforeend", documentCoverage(run.report, run.run_id));
    status.textContent = "";
  }
  if (run.journal.head_id !== run.run_id) status.textContent += (status.textContent ? " · " : "") + "Архивная редакция";
}
function disable(value: boolean) {
  busy = value;
  for (const control of panel.querySelectorAll<HTMLButtonElement | HTMLSelectElement>(
    'button:not([data-review="close"]),select,textarea',
  )) {
    if (value && !control.disabled) {
      control.disabled = true;
      control.dataset.locked = "";
    }
    if (!value && control.hasAttribute("data-locked")) {
      control.disabled = false;
      delete control.dataset.locked;
    }
  }
}
function failure(error: unknown) {
  return error instanceof Error ? error.message : "Не удалось выполнить запрос.";
}
async function refresh(run: api.Snapshot, signal: AbortSignal) {
  const journal = await api.loadJournal(run.run_id, signal);
  signal.throwIfAborted();
  run.journal = journal;
  journalReady = true;
}
export function syncOpenResults(run: api.Snapshot) {
  if (!active || active.run_id !== run.run_id || !panel.open) return;
  active.journal = run.journal;
  if (!editing && !busy) render();
}
function showPanel() {
  if (desktopReport.matches) panel.show();
  else panel.showModal();
}
export async function openResults(run: api.Snapshot, caseId?: string, initialTab: typeof tab = "findings") {
  owner?.abort();
  const ctrl = (owner = new AbortController());
  active = run;
  focusedCase = caseId;
  select<HTMLInputElement>("#case-prompt").value = "";
  pending = undefined;
  editing = undefined;
  tab = initialTab;
  journalReady = false;
  const comparison = run.report.comparison;
  const summary = select("#comparison-summary");
  summary.innerHTML = comparisonNotice(run.report);
  const changes = select("#revision-comparison");
  changes.hidden = !comparison || !run.parent_run_id;
  if (!changes.hidden && run.parent_run_id) {
    const parent = run.parent_run_id;
    select("#revision-changes").innerHTML = run.cards.filter(card => card.reason).map(card =>
      changeSummary(card) + ([[card.before, parent, "Было"], [card.after, run.run_id, "Стало"]] as const)
        .map(([finding, id, label]) => finding ? "<strong>" + label + "</strong><p>" + e(finding.reason) + "</p>"
          + finding.evidence.map(ev => `<blockquote>${e(ev.quote)}</blockquote><a href="/api${e(api.sourcePath(id, ev.source_file || ev.doc_id))}" download>${e(ev.source_file || ev.doc_id)} · ${e(ev.section_id)}</a>`).join("") : "")
        .join("")).join("") || "Выводы по проверенным пунктам не изменились.";
  }
  const revision = select<HTMLButtonElement>("#results-revision");
  revision.hidden = !comparison || run.journal.head_id !== run.run_id;
  revision.onclick = () => openUpload(run);
  typeFilter.innerHTML = options(
    run.report.findings.map((f) => f.type),
    types,
    "Все типы",
  );
  severityFilter.innerHTML = options(
    run.report.findings.map((f) => f.severity),
    severities,
    "Любая",
  );
  if (!panel.open) showPanel();
  render();
  disable(true);
  status.textContent = "Открываю серверный журнал…";
  try {
    await refresh(run, ctrl.signal);
    render();
  } catch (err) {
    if (!ctrl.signal.aborted) {
      status.textContent = failure(err);
      list.innerHTML = '<button data-review="refresh">Повторить загрузку</button>';
    }
  } finally {
    if (owner === ctrl) disable(false);
  }
}
async function persist(
  run: api.Snapshot,
  caseId: string,
  action: api.DecisionAction,
  wording: string | null,
) {
  const ctrl = owner;
  if (!ctrl || busy || !journalReady) return;
  const previous = action === "modified" ? editingPrevious : api.lastDecision(run, caseId)?.id ?? null;
  if (
    !pending ||
    pending.case_id !== caseId ||
    pending.action !== action ||
    pending.wording !== wording ||
    pending.previous_id !== previous
  )
    pending = prepareDecision(run, caseId, action, wording, previous);
  disable(true);
  status.textContent = "Сохраняю решение…";
  try {
    const saved = await saveDecision(run, pending, ctrl.signal);
    pending = undefined;
    editing = undefined;
    render();
    status.textContent = "Решение сохранено на сервере.";
    onSaved(run, saved);
  } catch (err) {
    if (ctrl.signal.aborted) return;
    if (err instanceof api.RequestError && err.status === 409) {
      pending = undefined;
      journalReady = false;
      try {
        await refresh(run, ctrl.signal);
        editingPrevious = api.lastDecision(run, caseId)?.id ?? null;
        render();
        const draft = list.querySelector<HTMLTextAreaElement>("textarea");
        if (draft && wording !== null) {
          draft.value = wording;
          draft.dispatchEvent(new Event("input", { bubbles: true }));
          draft.focus();
        }
      } catch {
        if (!ctrl.signal.aborted) {
          render();
          list.insertAdjacentHTML("afterbegin", '<button data-review="refresh">Обновить журнал</button>');
        }
      }
    }
    if (!ctrl.signal.aborted) status.textContent = failure(err);
  } finally {
    if (owner === ctrl) disable(false);
  }
}
async function download(run: api.Snapshot) {
  const ctrl = owner;
  if (!ctrl || busy) return;
  const format = select<HTMLSelectElement>("#report-format").value;
  if (format !== "docx" && format !== "html" && format !== "json") return;
  disable(true);
  try {
    const blob = await api.downloadReport(run.run_id, format, ctrl.signal);
    ctrl.signal.throwIfAborted();
    const href = URL.createObjectURL(blob),
      a = document.createElement("a");
    a.href = href;
    a.download = "Lumo-" + run.run_id + "." + format;
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(href), 30000);
    status.textContent = "Отчёт " + format.toUpperCase() + " готов к скачиванию.";
  } catch (err) {
    if (!ctrl.signal.aborted) status.textContent = failure(err);
  } finally {
    if (owner === ctrl) disable(false);
  }
}
export function bindResults(saved: typeof onSaved, source: typeof onSource,
  ask: (run: api.Snapshot, finding: api.Finding, question: string) => void) {
  onSaved = saved;
  onSource = source;
  desktopReport.addEventListener("change", () => {
    if (!panel.open) return;
    panel.close();
    showPanel();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && desktopReport.matches && panel.open && !document.querySelector("dialog:modal") && !event.defaultPrevented) {
      panel.close();
    }
  });
  panel.addEventListener("close", () => {
    if (panel.open) return;
    owner?.abort();
    owner = undefined;
    active = undefined;
    disable(false);
  });
  for (const filter of [typeFilter, severityFilter])
    filter.addEventListener("change", () => {
      editing = undefined;
      render();
    });
  list.addEventListener("toggle", event => {
    const details = event.target;
    if (!(details instanceof HTMLDetailsElement) || !details.open || !details.hasAttribute("data-wording-diff")) return;
    const id = details.closest<HTMLElement>("[data-history-event]")?.dataset.historyEvent;
    const item = active?.journal.items.find(entry => entry.id === id);
    if (!item) return;
    const diff = wordingDiff(item.before_text, item.after_text);
    const [before, after] = details.querySelectorAll("dd");
    before.innerHTML = diff.before;
    after.innerHTML = diff.after;
    details.removeAttribute("data-wording-diff");
  }, true);
  panel.addEventListener("input", event => {
    const field = event.target;
    if (!(field instanceof HTMLTextAreaElement) || !field.closest(".wording-form")) return;
    const preview = field.closest(".result-card")?.querySelector(".proposed-wording");
    if (preview) {
      select("span", preview).textContent = "Черновик правки";
      select("p", preview).textContent = field.value;
    }
  });
  panel.addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.target;
    if (form === select("#case-question") && active && !busy) {
      const field = select<HTMLInputElement>("#case-prompt");
      const finding = active.report.findings.find(f => f.case_id === focusedCase);
      if (finding && field.value.trim()) {
        panel.close();
        ask(active, finding, field.value.trim());
      }
      return;
    }
    if (!active || !(form instanceof HTMLFormElement) || !form.dataset.case) return;
    const input = select<HTMLTextAreaElement>("textarea", form),
      wording = input.value.trim();
    if (!wording) {
      input.focus();
      status.textContent = "Введите формулировку правки.";
      return;
    }
    void persist(active, form.dataset.case, "modified", wording);
  });
  panel.addEventListener("click", (event) => {
    const button =
      event.target instanceof Element ? event.target.closest<HTMLButtonElement>("button[data-review]") : null;
    const run = active;
    if (!button || !run) return;
    const key = button.dataset.review,
      caseId = button.dataset.case;
    if (key === "close") {
      panel.close();
      return;
    }
    if (busy || (!journalReady && key !== "refresh" && key !== "download")) return;
    if (key === "all-cases" || key === "previous-case" || key === "next-case") {
      const rows = run.report.findings;
      const index = rows.findIndex(f => f.case_id === focusedCase);
      select<HTMLInputElement>("#case-prompt").value = "";
      focusedCase = key === "all-cases" ? undefined : rows[index + (key === "next-case" ? 1 : -1)]?.case_id;
      render();
      select(".results-body").scrollTop = 0;
      return;
    }
    if (key === "previous-change" && button.dataset.event) {
      const details = list.querySelector<HTMLDetailsElement>(`[data-history-event="${CSS.escape(button.dataset.event)}"] details`);
      if (details) {
        details.open = true;
        select("summary", details).focus();
        details.scrollIntoView({ block: "nearest" });
      }
      return;
    }
    if (key === "open-question" && caseId) {
      focusedCase = undefined;
      editing = undefined;
      tab = "questions";
      render();
      const question = list.querySelector<HTMLElement>(`[data-question-case="${CSS.escape(caseId)}"]`);
      const details = question?.querySelector("details");
      if (details) details.open = true;
      question?.focus();
      return;
    }
    if (key === "findings" || key === "history" || key === "questions") {
      tab = key;
      editing = undefined;
      render();
      return;
    }
    if (key === "clear") {
      typeFilter.value = "";
      severityFilter.value = "";
      render();
      return;
    }
    if (key === "download") {
      void download(run);
      return;
    }
    if (key === "refresh") {
      void openResults(run, focusedCase);
      return;
    }
    if (key === "cancel") {
      editing = undefined;
      pending = undefined;
      render();
      return;
    }
    if (!caseId) return;
    if (key === "modified") {
      if (editing !== caseId) {
        editing = caseId;
        editingPrevious = api.lastDecision(run, caseId)?.id ?? null;
        render();
      }
      list.querySelector("textarea")?.focus();
      return;
    }
    if (key === "source") {
      const row = run.report.findings.find((f) => f.case_id === caseId);
      const ev = row?.evidence[Number(button.dataset.index)];
      if (ev) {
        panel.close();
        onSource(run, ev, caseId);
      }
      return;
    }
    if (key === "accepted" || key === "rejected" || key === "referred") void persist(run, caseId, key, null);
  });
}
