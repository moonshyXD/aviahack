import * as api from "./agent";
import { decisionLabels, prepareDecision, saveDecision } from "./editorial";
import { highlightedQuote } from "./highlight";
import { docTitle, explainFinding, target } from "./presentation";
import { runLabel } from "./reader";
import { escapeHtml as e, select } from "./ui";

const panel = select<HTMLDialogElement>("#results");
const list = select("#results-list"),
  status = select("#results-status");
const typeFilter = select<HTMLSelectElement>("#result-type"),
  severityFilter = select<HTMLSelectElement>("#result-severity");
const types: Record<string, string> = {
  dates: "Даты и сроки",
  numeric: "Числовые значения",
  units: "Единицы измерения",
  revision: "Редакция",
  terminology: "Терминология",
  modality: "Обязательность",
};
const severities: Record<string, string> = {
  high: "Высокая",
  medium: "Средняя",
  low: "Низкая",
  review: "Уточняет эксперт",
  info: "Информационная",
};
const verdicts: Record<string, string> = {
  compatible: "Согласовано",
  conflict: "Расхождение",
  needs_expert: "Нужен эксперт",
};
const verbs: Record<api.DecisionAction, string> = {
  accepted: "Принять",
  rejected: "Отклонить",
  modified: "Изменить",
  referred: "Передать эксперту",
};
const dateTime = new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeStyle: "medium" });
let active: api.Snapshot | undefined,
  tab: "findings" | "history" = "findings";
let owner: AbortController | undefined,
  busy = false,
  journalReady = false;
let editing: string | undefined, pending: api.DecisionRequest | undefined;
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
function toolsFor(run: api.Snapshot, c: api.EditorialCase) {
  if (run.journal.head_id !== run.run_id || !journalReady) return "";
  const last = api.lastDecision(run, c.case_id);
  return (
    '<div class="finding-actions">' +
    c.actions
      .map(
        (a) =>
          '<button type="button" class="decision-' +
          a +
          '" data-review="' +
          a +
          '" data-case="' +
          e(c.case_id) +
          '"' +
          (last?.action === a && a !== "modified" ? " disabled" : "") +
          ">" +
          verbs[a] +
          "</button>",
      )
      .join("") +
    "</div>"
  );
}
function findingRow(run: api.Snapshot, f: api.Finding) {
  const c = run.journal.cases.find((item) => item.case_id === f.case_id),
    last = api.lastDecision(run, f.case_id),
    source = target(f);
  const immutable = run.journal.head_id !== run.run_id;
  const tone = ["high", "medium", "low", "info", "review"].includes(f.severity) ? f.severity : "info";
  const address = source ? docTitle(source.doc_id) + " · пункт " + source.section_id : f.case_id;
  const evidence = f.evidence
    .map(
      (ev, i) =>
        '<button type="button" data-review="source" data-case="' +
        e(f.case_id) +
        '" data-index="' +
        i +
        '">' +
        e(docTitle(ev.doc_id)) +
        " · п. " +
        e(ev.section_id) +
        " · ред. " +
        e(ev.version) +
        "</button>",
    )
    .join("");
  const draft =
    editing === f.case_id && c && !immutable
      ? '<form class="wording-form" data-case="' +
        e(f.case_id) +
        '"><label>Ваша формулировка<textarea name="wording" rows="3" maxlength="16000" required>' +
        e(last?.action === "modified" ? last.after_text : c.proposal) +
        '</textarea></label><div class="finding-actions"><button type="submit" class="decision-accepted">Сохранить</button><button type="button" data-review="cancel">Отмена</button></div></form>'
      : "";
  return (
    '<article class="result-card" data-result-case="' +
    e(f.case_id) +
    '"><div class="result-codes"><span>' +
    e(types[f.type] || f.type) +
    '</span><span class="severity ' +
    tone +
    '">Критичность · ' +
    e(severities[f.severity] || f.severity) +
    "</span></div>" +
    "<h3>" +
    e(address) +
    '</h3><span class="finding-verdict">' +
    e(verdicts[f.verdict] || f.verdict) +
    "</span>" +
    (source
      ? '<div class="quote-block"><span>В документе</span><blockquote>' +
        highlightedQuote(source.quote, source, f) +
        "</blockquote></div>"
      : "") +
    (c?.proposal && f.verdict === "conflict"
      ? '<div class="proposed-wording"><span>Предложение агента</span><p>' + e(c.proposal) + "</p></div>"
      : "") +
    '<p class="case-reason">' +
    e(explainFinding(f)) +
    "</p>" +
    (evidence ? '<div class="result-sources">' + evidence + "</div>" : "") +
    (last
      ? '<p class="saved-choice">Решение редактора · <strong>' +
        e(decisionLabels[last.action]) +
        "</strong>" +
        (last.action === "modified" ? "<br>" + e(last.after_text) : "") +
        "</p>"
      : "") +
    (draft || (c ? toolsFor(run, c) : "")) +
    "</article>"
  );
}
function historyRow(item: api.DecisionEvent) {
  return (
    '<article class="journal-row"><div class="event-meta"><time datetime="' +
    e(item.created_at) +
    '">' +
    e(dateTime.format(new Date(item.created_at))) +
    "</time><span>Редактор · " +
    e(item.editor) +
    "</span></div>" +
    "<h3>" +
    e(decisionLabels[item.action]) +
    "</h3><p>" +
    e(docTitle(item.doc_id)) +
    " · пункт " +
    e(item.section_id) +
    " · редакция " +
    e(item.version) +
    "</p>" +
    "<details><summary>Посмотреть запись</summary><dl><dt>До решения</dt><dd>" +
    e(item.before_text) +
    "</dd><dt>После решения</dt><dd>" +
    e(item.after_text) +
    "</dd></dl>" +
    (item.question ? "<p>" + e(item.question) + "</p>" : "") +
    "</details></article>"
  );
}
function render() {
  const run = active;
  if (!run) return;
  select("#results-filters").hidden = tab !== "findings";
  for (const button of panel.querySelectorAll<HTMLButtonElement>(".results-tabs button"))
    button.setAttribute("aria-pressed", String(button.dataset.review === tab));
  if (tab === "history") {
    list.innerHTML = run.journal.items.length
      ? [...run.journal.items].reverse().map(historyRow).join("")
      : '<p class="results-empty">Решений пока нет. Здесь появятся действия редактора по этой сверке.</p>';
    status.textContent = "Записей в журнале: " + run.journal.items.length;
  } else {
    const rows = run.report.findings.filter(
      (f) =>
        (!typeFilter.value || typeFilter.value === f.type) &&
        (!severityFilter.value || severityFilter.value === f.severity),
    );
    list.innerHTML = rows.length
      ? rows.map((f) => findingRow(run, f)).join("")
      : '<p class="results-empty">' +
        (run.report.findings.length
          ? 'Нет пунктов с таким сочетанием фильтров.</p><button type="button" data-review="clear">Сбросить фильтры</button>'
          : "В этом прогоне нет проверенных пунктов.</p>");
    status.textContent = "Показано пунктов: " + rows.length + " из " + run.report.findings.length;
  }
  if (run.journal.head_id !== run.run_id) status.textContent += " · Архивная редакция";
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
export async function openResults(run: api.Snapshot) {
  owner?.abort();
  const ctrl = (owner = new AbortController());
  active = run;
  pending = undefined;
  editing = undefined;
  tab = "findings";
  journalReady = false;
  select("#results-pack").textContent =
    runLabel(run) + " · " + run.analysis_date.split("-").reverse().join(".");
  const link = new URL(location.href);
  link.search = "";
  link.searchParams.set("run", run.run_id);
  select<HTMLAnchorElement>("#report-link").href = link.href;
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
  if (!panel.open) panel.showModal();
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
  const last = api.lastDecision(run, caseId);
  if (
    !pending ||
    pending.case_id !== caseId ||
    pending.action !== action ||
    pending.wording !== wording ||
    pending.previous_id !== (last?.id || null)
  )
    pending = prepareDecision(run, caseId, action, wording);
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
        render();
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
export function bindResults(saved: typeof onSaved, source: typeof onSource) {
  onSaved = saved;
  onSource = source;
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
  panel.addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.target;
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
    if (busy) return;
    if (key === "findings" || key === "history") {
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
      void openResults(run);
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
      editing = caseId;
      render();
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
