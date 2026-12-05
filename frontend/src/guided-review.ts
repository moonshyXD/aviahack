import { highlightedProposal } from "./highlight";
import { syncOpenResults } from "./results";
import { z } from "zod";
import * as api from "./agent";
import { decisionLabels, prepareDecision, reviewWording, saveDecision } from "./editorial";
import { findingTerms } from "./finding-terms";
import { explainFinding, expertScoreHelp, findingAddress, docTitle, citationLocation } from "./presentation";
import { action, agentSays, escapeHtml as e, icon, openDialog, select } from "./ui";

const choices: Record<api.DecisionAction, string> = {
  accepted: "Принять", rejected: "Отклонить", modified: "Редактировать", referred: "Эксперту",
};
const savedRequest = z.object({
  operation_id: z.uuid(), case_id: z.string(), action: z.enum(["accepted", "rejected", "modified", "referred"]),
  previous_id: z.uuid().nullable(), wording: z.string().nullable(),
});
const key = (run: api.Snapshot) => "lumo-guided-pending:" + run.run_id;
function readPending(run: api.Snapshot) {
  try {
    return savedRequest.safeParse(JSON.parse(sessionStorage.getItem(key(run)) || "null")).data;
  } catch { return undefined; }
}

let active: { run: api.Snapshot; finding: api.Finding; node: HTMLElement } | undefined;
export function guidedSubject(run: api.Snapshot) {
  return active?.run.run_id === run.run_id ? active.finding : undefined;
}
export function leaveGuided() {
  if (active) syncGuidedWording(active.run, active.finding.case_id);
  active?.node.querySelector(".guided-controls")?.remove();
  active = undefined;
}
export function syncGuidedWording(run: api.Snapshot, caseId: string) {
  const c = run.journal.cases.find(item => item.case_id === caseId);
  const finding = run.report.findings.find(item => item.case_id === caseId);
  if (!c || !finding) return;
  const wording = reviewWording(run, c);
  const selector = `.guided-case[data-run="${CSS.escape(run.run_id)}"][data-case="${CSS.escape(caseId)}"] .guided-proposal`;
  for (const proposal of document.querySelectorAll(selector)) {
    select("strong", proposal).textContent = wording.label;
    select("blockquote", proposal).innerHTML = highlightedProposal(wording.text, finding.type);
  }
}
function reportLink(run: api.Snapshot, standalone: boolean) {
  return action("full-report", "Весь отчёт", false, run.run_id, standalone ? undefined : null);
}
function openGuidedSources(run: api.Snapshot, finding: api.Finding) {
  const sources = finding.evidence;
  const details = findingTerms(finding, false);
  if (!sources.length) {
    openDialog(findingAddress(finding), "Источники", "<p>К этому пункту не приложены цитаты.</p>" + details, "side");
    return;
  }
  openDialog(findingAddress(finding), "Источники", `<section class="source-queue" data-case="${e(finding.case_id)}">
    <div class="source-stage"><span class="source-icon" aria-hidden="true">${icon("sheet")}</span><strong data-source-title></strong></div>
    <div class="gallery-controls" role="group" ${sources.length === 1 ? "hidden" : ""} aria-label="Переключение источников">
      <button type="button" data-prev aria-label="Предыдущий источник">${icon("arrow")}</button><output aria-live="polite"></output>
      <button type="button" data-next aria-label="Следующий источник">${icon("arrow")}</button></div>
    <p class="source-address"></p><blockquote></blockquote>
    <details class="fold-control"><summary>Подробности сверки</summary>${details}</details>
    <footer><button type="button" data-run="${e(run.run_id)}">Открыть документ</button></footer></section>`, "side");
  const queue = select<HTMLElement>(".source-queue", select("#dialog-body"));
  const back = select<HTMLButtonElement>("[data-prev]", queue), next = select<HTMLButtonElement>("[data-next]", queue);
  const open = select<HTMLButtonElement>("footer button", queue);
  function show(index: number) {
    const source = sources[index];
    select("[data-source-title]", queue).textContent = docTitle(source.doc_id);
    select(".source-address", queue).textContent = citationLocation(source) + (source.version ? " · Редакция " + source.version : "");
    select("blockquote", queue).textContent = source.quote;
    select("output", queue).textContent = (index + 1) + " из " + sources.length;
    Object.assign(open.dataset, { doc: source.source_file || source.doc_id, section: source.section_id, version: source.version });
    back.disabled = index === 0;
    next.disabled = index === sources.length - 1;
    back.onclick = () => show(index - 1);
    next.onclick = () => show(index + 1);
  }
  show(0);
}
export function showGuided(run: api.Snapshot) {
  leaveGuided();
  const cases = run.journal.cases.filter(c => c.actions.length && run.report.findings.some(f => f.case_id === c.case_id));
  let pending = readPending(run);
  if (pending && run.journal.items.some(i => i.id === pending?.operation_id && i.case_id === pending.case_id)) {
    sessionStorage.removeItem(key(run));
    pending = undefined;
  }
  if (run.journal.head_id !== run.run_id) {
    const draft = pending?.action === "modified" && pending.wording
      ? `<div class="guided-wording"><label>Ваш черновик · ${e(pending.case_id)}<textarea readonly rows="3">${e(pending.wording)}</textarea></label>
        <button type="button" class="action" data-select-draft>Выделить текст для копирования</button></div>` : "";
    const message = agentSays("<h2>Архивная редакция</h2><p>Здесь можно прочитать результаты и решения по этой редакции.</p>" + draft + reportLink(run, !draft));
    message.querySelector("[data-select-draft]")?.addEventListener("click", () => {
      const field = select<HTMLTextAreaElement>("textarea", message);
      field.focus();
      field.select();
    });
    return;
  }
  const current = cases.find(c => c.case_id === pending?.case_id)
    || cases.find(c => !api.lastDecision(run, c.case_id));
  const finding = run.report.findings.find(f => f.case_id === current?.case_id);
  if (!current || !finding) {
    const title = cases.length ? "Все решения сохранены" : "Нет пунктов для решения";
    const reason = run.report.coverage?.empty_reason;
    const text = cases.length ? "В журнале можно посмотреть, кто и что решил по каждому пункту."
      : reason?.startsWith("Нет проверяемых инструкций или сопоставимых норм")
        ? "Добавьте инструкцию или документ с требованием к той же операции, чтобы их можно было сравнить."
        : reason || "Подробности проверки доступны в полном отчёте.";
    agentSays(`<div class="reply-bubble"><h2>${title}</h2><p>${e(text)}</p></div>${reportLink(run, true)}`);
    return;
  }
  const votes = current.actions.filter(a => a === "accepted" || a === "rejected").map(a =>
    `<button type="button" class="reaction" data-choice="${a}" title="${choices[a]}" aria-label="${choices[a]}">${icon("thumb")}</button>`).join("");
  const buttons = (votes ? `<div class="reaction-pair" role="group" aria-label="Решение по правке">${votes}</div>` : "")
    + (current.actions.includes("modified") ? `<button type="button" class="edit-decision" data-choice="modified" aria-label="Редактировать правку" title="Редактировать правку">${icon("pencil")}<span>Редактировать правку</span></button>` : "")
    + (current.actions.includes("referred") ? '<button type="button" class="refer-decision" data-choice="referred" aria-label="Передать эксперту">Эксперту</button>' : "");
  const wording = reviewWording(run, current);
  const proposal = wording.text && finding.verdict === "conflict"
    ? `<div class="guided-proposal"><strong>${wording.label}</strong><blockquote>${highlightedProposal(wording.text, finding.type)}</blockquote></div>` : "";
  const node = agentSays(`<section class="guided-case" data-case="${e(current.case_id)}" data-run="${e(run.run_id)}">
    <div class="reply-bubble"><p class="step-number">Пункт ${cases.indexOf(current) + 1} из ${cases.length}</p><h2>${e(findingAddress(finding))}</h2>
    <p>${e(explainFinding(finding))}</p>
    ${proposal}<div class="guided-score">${expertScoreHelp(finding)}</div></div>
    <div class="guided-toolbar"><div class="guided-controls"><div class="guided-options review-controls">${buttons}</div>
    <form class="guided-wording" hidden><label>Ваша формулировка<textarea required maxlength="16000" rows="3"></textarea></label>
    <button class="action" type="submit">Сохранить</button><button type="button" class="action" data-cancel>Отмена</button></form>
    <p class="guided-status" role="status"></p></div>
    <div class="guided-resources">
      <button type="button" data-panel="sources" aria-haspopup="dialog">Источники</button>${reportLink(run, false)}</div></div></section>`);
  node.querySelector<HTMLButtonElement>('[data-panel="sources"]')?.addEventListener("click", () => openGuidedSources(run, finding));
  active = { run, finding, node };
  const controls = select(".guided-controls", node);
  const form = select<HTMLFormElement>("form", controls);
  const input = select<HTMLTextAreaElement>("textarea", form);
  const options = select(".guided-options", controls);
  const status = select(".guided-status", controls);
  const last = api.lastDecision(run, current.case_id);
  const previous = last?.id ?? null;
  if (pending && last && pending.previous_id !== last.id) {
    status.textContent = "Решение в журнале изменилось. Сохранено: " + decisionLabels[last.action] + ". Проверьте свой выбор и подтвердите ещё раз.";
    const keep = document.createElement("button");
    keep.type = "button";
    keep.className = "action";
    keep.textContent = "Оставить сохранённое решение";
    keep.addEventListener("click", () => {
      if (active?.node !== node || saving) return;
      sessionStorage.removeItem(key(run));
      showGuided(run);
    });
    controls.append(keep);
  } else if (pending) status.textContent = "Сервер ещё не подтвердил решение. Проверьте и повторите сохранение.";
  input.value = pending?.wording ?? wording.text;
  const previewDraft = () => {
    const preview = node.querySelector(".guided-proposal");
    if (!preview) return;
    select("strong", preview).textContent = "Черновик правки";
    select("blockquote", preview).textContent = input.value;
  };
  input.addEventListener("input", previewDraft);
  const edit = (value: boolean) => {
    form.hidden = !value;
    options.hidden = value;
    if (value) input.focus();
  };
  if (pending?.action === "modified") {
    edit(true);
    previewDraft();
  }
  let saving = false;
  async function commit(choice: api.DecisionAction, wording: string | null = null) {
    if (saving || active?.node !== node || !current?.actions.includes(choice)) return;
    saving = true;
    const request = pending && pending.action === choice && pending.wording === wording && pending.previous_id === previous
      ? pending : prepareDecision(run, current.case_id, choice, wording, previous);
    pending = request;
    sessionStorage.setItem(key(run), JSON.stringify(request));
    controls.querySelectorAll<HTMLButtonElement>("button").forEach(b => b.disabled = true);
    input.readOnly = true;
    status.textContent = "Сохраняю решение…";
    try {
      await saveDecision(run, request, AbortSignal.timeout(20000));
      syncOpenResults(run);
      if (active?.node !== node) return;
      sessionStorage.removeItem(key(run));
      agentSays(`<p>${e(current.case_id)} · ${e(decisionLabels[choice])}. Решение сохранено.</p>`);
      showGuided(run);
    } catch (error) {
      if (active?.node !== node) return;
      try {
        const journal = await api.loadJournal(run.run_id, AbortSignal.timeout(15000));
        if (active?.node !== node) return;
        run.journal = journal;
        syncOpenResults(run);
        if (journal.head_id !== run.run_id || journal.items.some(i => i.id === request.operation_id) ||
            error instanceof api.RequestError && error.status === 409) {
          showGuided(run);
          return;
        }
      } catch { /* The same operation can be retried after reconnecting. */ }
      status.textContent = "Не удалось подтвердить запись. Повторите сохранение.";
    } finally {
      saving = false;
      input.readOnly = false;
      controls.querySelectorAll<HTMLButtonElement>("button").forEach(b => b.disabled = false);
    }
  }
  controls.addEventListener("click", event => {
    const button = event.target instanceof Element ? event.target.closest("button") : null;
    if (!button || active?.node !== node) return;
    if (button.hasAttribute("data-cancel")) {
      input.value = reviewWording(run, current).text;
      syncGuidedWording(run, current.case_id);
      if (pending?.action === "modified") {
        pending = undefined;
        sessionStorage.removeItem(key(run));
      }
      edit(false);
      options.querySelector<HTMLButtonElement>('[data-choice="modified"]')?.focus();
      return;
    }
    const choice = current.actions.find(a => a === button.dataset.choice);
    if (choice === "modified") edit(true);
    else if (choice) void commit(choice);
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    if (input.value.trim()) void commit("modified", input.value.trim());
  });
}
