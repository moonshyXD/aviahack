import { highlightedProposal } from "./highlight";
import { syncOpenResults } from "./results";
import { z } from "zod";
import * as api from "./agent";
import { decisionLabels, prepareDecision, refreshJournal, reviewWording, sendDecision } from "./editorial";
import { emptyComparisonMessage } from "./presentation";
import { action, agentSays, escapeHtml as e, icon, reducedMotion, select } from "./ui";
import { canChoose, completion, reviewCard } from "./review-card";
import { openGuidedSources } from "./review-sources";
import { bindSwipe, dismissPaper } from "./swipe";

export type ReviewOptions = {
  extras?: (finding: api.Finding) => string;
  finish?: () => string;
  preferred?: string;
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

let active: { run: api.Snapshot; finding: api.Finding; node: HTMLElement; stop: () => void; options: ReviewOptions } | undefined;
export function guidedSubject(run: api.Snapshot) {
  return active?.run.run_id === run.run_id ? active.finding : undefined;
}
export function leaveGuided() {
  if (active) {
    active.stop();
    syncGuidedWording(active.run, active.finding.case_id);
    active.node.querySelector(".guided-controls")?.remove();
    active.node.querySelector('[data-choice="modified"]')?.remove();
    active.node.querySelector(".review-paper")?.removeAttribute("data-swipable");
    active.node.classList.add("review-archive");
  }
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
function stored(run: api.Snapshot, request: api.DecisionRequest) {
  const latest = api.lastDecision(run, request.case_id);
  return run.journal.head_id === run.run_id && latest?.id === request.operation_id &&
    latest.action === request.action && latest.previous_id === request.previous_id;
}

function showReadOnly(run: api.Snapshot, title: string, pending?: api.DecisionRequest) {
  const draft = pending?.action === "modified" && pending.wording
    ? `<div class="guided-wording"><label>Ваш черновик · ${e(pending.case_id)}<textarea readonly rows="3">${e(pending.wording)}</textarea></label>
       <button type="button" class="action" data-select-draft>Выделить текст для копирования</button></div>` : "";
  const message = agentSays("<h2>" + e(title) + "</h2><p>Решения по этой редакции можно посмотреть в отчёте.</p>" + draft + reportLink(run, !draft));
  message.querySelector("[data-select-draft]")?.addEventListener("click", () => {
    const field = select<HTMLTextAreaElement>("textarea", message);
    field.focus();
    field.select();
  });
  return message;
}

function restoreReadOnlyDrafts(run: api.Snapshot, pending?: api.DecisionRequest) {
  const storage = "lumo-guided-drafts:" + run.run_id;
  const drafts = new Map<string, api.DecisionRequest>();
  try {
    const saved = z.array(savedRequest).safeParse(JSON.parse(sessionStorage.getItem(storage) || "[]"));
    for (const draft of saved.data ?? []) {
      drafts.set(draft.case_id, draft);
    }
    if (pending) {
      if (pending.action === "modified") {
        drafts.set(pending.case_id, pending);
        sessionStorage.setItem(storage, JSON.stringify([...drafts.values()]));
      }
      sessionStorage.removeItem(key(run));
    }
  } catch {
    if (pending?.action === "modified") {
      drafts.set(pending.case_id, pending);
    }
  }
  for (const draft of drafts.values()) {
    if (!document.getElementById("draft-" + draft.operation_id)) {
      const message = showReadOnly(run, "Черновик правки " + draft.case_id, draft);
      message.id = "draft-" + draft.operation_id;
    }
  }
}

export function showGuided(run: api.Snapshot, options: ReviewOptions = active?.options ?? {}) {
  leaveGuided();
  const byId = new Map(run.journal.cases.map(item => [item.case_id, item]));
  const cases = run.report.findings.flatMap(finding => {
    const item = byId.get(finding.case_id);
    return item?.actions.some(action => canChoose(item, finding, action)) ? [item] : [];
  });
  let pending = readPending(run);
  if (pending && stored(run, pending)) {
    sessionStorage.removeItem(key(run));
    pending = undefined;
  }
  if (run.journal.head_id !== run.run_id) {
    showReadOnly(run, "Архивная редакция", pending);
    return;
  }
  if (pending) {
    const entry = byId.get(pending.case_id);
    const subject = run.report.findings.find(item => item.case_id === pending?.case_id);
    if (!entry || !subject || !canChoose(entry, subject, pending.action)) {
      restoreReadOnlyDrafts(run, pending);
      pending = undefined;
    }
  } else {
    restoreReadOnlyDrafts(run);
  }
  const answered = new Set(run.journal.items.map(event => event.case_id));
  const remaining = cases.filter(item => !answered.has(item.case_id));
  const current = cases.find(c => c.case_id === pending?.case_id)
    || remaining.find(c => c.case_id === options.preferred) || remaining[0];
  const finding = run.report.findings.find(f => f.case_id === current?.case_id);
  if (!current || !finding) {
    const empty = emptyComparisonMessage(run.report);
    const title = cases.length ? "Все решения сохранены" : run.report.findings.length ? "Сверка завершена" : empty.title;
    const text = cases.length ? "В журнале можно посмотреть, кто и что решил по каждому пункту."
      : run.report.findings.length ? "Результаты сверки доступны в полном отчёте." : empty.text;
    const actions = (options.finish?.() || "") + reportLink(run, true);
    agentSays(completion(title, text, actions));
    return;
  }
  const wording = reviewWording(run, current);
  const html = reviewCard(run, current, finding, options.extras?.(finding) || "", reportLink(run, false));
  const node = agentSays(html);
  const card = select(".guided-case", node);
  const controls = select(".guided-controls", node);
  select('[data-panel="sources"]', card).onclick = () => openGuidedSources(run, finding);
  const form = select<HTMLFormElement>("form", controls);
  const input = select<HTMLTextAreaElement>("textarea", form);
  const buttons = select(".guided-options", controls);
  const status = select(".guided-status", controls);
  const last = api.lastDecision(run, current.case_id);
  const previous = last?.id ?? null;
  const conflict = pending && last && pending.previous_id !== last.id;
  if (conflict && last) {
    status.textContent = "Решение в журнале изменилось. Сохранено: " + decisionLabels[last.action] + ". Проверьте свой выбор и подтвердите ещё раз.";
    const keep = document.createElement("button");
    keep.type = "button";
    keep.dataset.keep = "";
    keep.className = "action";
    keep.textContent = "Оставить сохранённое решение";
    keep.addEventListener("click", () => {
      if (active?.node !== node || saving) return;
      sessionStorage.removeItem(key(run));
      showGuided(run, options);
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
    buttons.hidden = value;
    card.toggleAttribute("data-editing", value);
    select<HTMLDetailsElement>(".review-details", card).open = value;
    if (value && !document.querySelector("dialog[open]")) {
      input.focus();
    }
  };
  if (pending?.action === "modified") {
    edit(true);
    previewDraft();
  }
  if (conflict || pending?.action === "modified") {
    controls.scrollIntoView({ block: "nearest" });
  }
  let saving = false;
  let verifying = false;
  let rejectedOperation: string | undefined;
  const owner = new AbortController();
  const swipe = bindSwipe(card, vote => form.hidden && allowed(vote), vote => void commit(vote));
  function stop() {
    owner.abort();
    swipe.destroy();
    card.getAnimations({ subtree: true }).forEach(animation => animation.cancel());
  }
  active = { run, finding, node, options, stop };

  function allowed(choice: api.DecisionAction) {
    if (saving || verifying || card.inert || active?.node !== node || !current || !finding) {
      return false;
    }
    if (run.journal.head_id !== run.run_id || !canChoose(current, finding, choice)) {
      return false;
    }
    const live = run.journal.cases.find(item => item.case_id === current.case_id);
    return Boolean(live?.actions.includes(choice));
  }

  function lock(value: boolean) {
    saving = value;
    card.toggleAttribute("data-saving", value);
    card.querySelectorAll<HTMLButtonElement>("[data-choice], form button, [data-keep]").forEach(button => {
      button.disabled = value || verifying;
    });
    input.readOnly = value || verifying;
  }

  async function advance(request: api.DecisionRequest) {
    sessionStorage.removeItem(key(run));
    const choice = request.action;
    const vote = choice === "accepted" || choice === "rejected";
    const title = decisionLabels[choice];
    status.textContent = title;
    if (vote && node === select("#thread").lastElementChild) {
      await dismissPaper(card, choice);
    }
    if (active?.node !== node) {
      return;
    }
    const shouldFocus = !document.querySelector("dialog[open]") &&
      (node.contains(document.activeElement) || document.activeElement === document.body);
    const previousScroll = select("#chat-scroll").scrollTop;
    const where = e(request.case_id);
    const receipt = agentSays(`<div class="vote-receipt" data-vote="${choice}">${icon(choice === "rejected" ? "thumb" : "check")}
      <h2>${where} · ${e(title)}</h2></div>`);
    receipt.classList.add("receipt-message");
    showGuided(run, options);
    const next = select("#thread").lastElementChild;
    const heading = next?.querySelector<HTMLElement>("h2");
    if (shouldFocus) {
      heading?.focus({ preventScroll: true });
    } else if (document.querySelector("dialog[open]")) {
      select("#chat-scroll").scrollTop = previousScroll;
    }
    if (vote && !reducedMotion.matches) {
      const incoming = next?.querySelector<HTMLElement>(".guided-case, .review-finish");
      if (!incoming) {
        return;
      }
      incoming.inert = true;
      incoming.animate(
        [{transform:"translateY(36px) scale(.936)", opacity:0}, {transform:"none", opacity:1}],
        {duration:280, easing:"cubic-bezier(.22,.74,.24,1)"},
      ).finished.catch(() => undefined).finally(() => {
        incoming.inert = false;
        if (shouldFocus && document.activeElement === document.body && !document.querySelector("dialog[open]")) {
          heading?.focus({ preventScroll: true });
        }
      });
    }
  }

  async function verify(request: api.DecisionRequest) {
    verifying = true;
    lock(true);
    status.textContent = "Проверяю запись…";
    try {
      await refreshJournal(run, AbortSignal.any([owner.signal, AbortSignal.timeout(15000)]));
      if (active?.node !== node) {
        return;
      }
      syncOpenResults(run);
    } catch {
      if (active?.node === node) {
        swipe.reset();
        status.innerHTML = 'Не удалось прочитать журнал. <button class="action" type="button" data-refresh>Обновить журнал</button>';
        lock(false);
      }
      return;
    }
    verifying = false;
    if (stored(run, request)) {
      await advance(request);
      return;
    }
    swipe.reset();
    const latest = api.lastDecision(run, request.case_id);
    const permitted = run.journal.cases.find(item => item.case_id === request.case_id)?.actions.includes(request.action);
    if (run.journal.head_id !== run.run_id || !permitted || (latest?.id ?? null) !== request.previous_id) {
      showGuided(run, options);
      return;
    }
    if (rejectedOperation === request.operation_id) {
      verifying = true;
      status.innerHTML = 'Данные изменились. <button class="action" type="button" data-refresh>Обновить журнал</button>';
      lock(false);
      return;
    }
    status.textContent = "Не удалось подтвердить запись. Повторите сохранение.";
    lock(false);
  }

  async function commit(choice: api.DecisionAction, wording: string | null = null) {
    if (!current || !allowed(choice)) {
      swipe.reset();
      return;
    }
    const retry = pending?.case_id === current.case_id && pending.action === choice &&
      pending.wording === wording && pending.previous_id === previous;
    const request = retry && pending ? pending : prepareDecision(run, current.case_id, choice, wording, previous);
    pending = request;
    try {
      sessionStorage.setItem(key(run), JSON.stringify(request));
    } catch {
      swipe.reset();
      status.textContent = "Разрешите хранение данных сеанса, чтобы сохранить решение.";
      return;
    }
    lock(true);
    status.textContent = "Сохраняю решение…";
    try {
      await sendDecision(run, request, AbortSignal.any([owner.signal, AbortSignal.timeout(20000)]));
    } catch (error) {
      if (error instanceof api.RequestError && error.status === 409) {
        rejectedOperation = request.operation_id;
      }
      if (owner.signal.aborted) {
        return;
      }
    }
    await verify(request);
  }

  card.addEventListener("click", event => {
    const button = event.target instanceof Element ? event.target.closest("button") : null;
    if (!button || active?.node !== node) return;
    if (button.hasAttribute("data-refresh") && pending && !saving) {
      void verify(pending);
      return;
    }
    if (button.hasAttribute("data-cancel")) {
      input.value = reviewWording(run, current).text;
      syncGuidedWording(run, current.case_id);
      if (pending?.action === "modified") {
        pending = undefined;
        sessionStorage.removeItem(key(run));
      }
      edit(false);
      card.querySelector<HTMLButtonElement>('[data-choice="modified"]')?.focus();
      return;
    }
    const choice = current.actions.find(a => a === button.dataset.choice);
    if (choice === "modified" && allowed(choice)) {
      edit(true);
    } else if (choice) {
      void commit(choice);
    }
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    if (input.value.trim()) {
      void commit("modified", input.value.trim());
    }
  });
}
