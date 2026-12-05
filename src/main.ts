import { z } from "zod";
import * as api from "./agent";
import { bindResults, openResults } from "./results";
import { prepareDecision, saveDecision, decisionLabels } from "./editorial";
import { cedar, frost, nextAppendix, type Sample } from "./fixtures";
import {
  advice,
  changeSummary,
  choices,
  diagnostics,
  docTitle,
  findingCard,
  months,
  relatedFinding,
  sourceButtons,
  target,
  verdictText,
} from "./presentation";
import { backToConversation, openDocument, resetReader, retrySource, runLabel, setSnapshots } from "./reader";
import {
  action,
  agentSays,
  bindComposer,
  dialog,
  entry,
  escapeHtml as e,
  icon,
  openChat,
  openDialog,
  reply,
  resetShell,
  select,
  setBusy,
  setView,
  thinking,
  thread,
  userSays,
} from "./ui";

const storageKey = "lumo-editor-session-v1";
const stateSchema = z.object({
  opened: z.boolean(),
  active: z.uuid().optional(),
  base: z.uuid().optional(),
  rebase: z.uuid().optional(),
  revised: z.uuid().optional(),
  frost: z.uuid().optional(),
  operations: z.record(z.string(), z.uuid()),
});
type Session = z.infer<typeof stateSchema>;
const empty = (): Session => ({ opened: false, operations: {} });
function readSession(): Session {
  try {
    return stateSchema.parse(JSON.parse(sessionStorage.getItem(storageKey) || "null"));
  } catch {
    return empty();
  }
}
let session = readSession();
let sharedRun: api.Snapshot | undefined;
const runs = new Map<string, api.Snapshot>();
let proposed: api.Preview | undefined;
let controller: AbortController | null = null;
let retry: (() => void) | undefined;
let alerts: api.Notice[] = [];
let notificationsLoad = 0;
const save = () => {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(session));
  } catch {
    /* Storage is optional. */
  }
};
function operation(key: string) {
  const id = (session.operations[key] ||= crypto.randomUUID());
  save();
  return id;
}
function revisionBase() {
  return runs.get(session.rebase || session.base || "");
}
function currentRun() {
  if (sharedRun) return sharedRun;
  return runs.get(session.active || "") || latestRun();
}
function latestRun() {
  return runs.get(session.frost || session.revised || "") || revisionBase();
}
function primary(run: api.Snapshot) {
  const rows = run.report.findings;
  return (
    rows.find((f) => f.expert_review?.required || f.verdict === "needs_expert") ||
    rows.find((f) => f.verdict === "conflict") ||
    rows[0]
  );
}
function allRuns() {
  if (sharedRun) return [sharedRun];
  return [session.base, session.rebase, session.revised, session.frost].flatMap((id) =>
    id && runs.has(id) ? [runs.get(id)!] : [],
  );
}
function retire(...names: string[]) {
  for (const name of names)
    thread.querySelectorAll('button[data-action="' + name + '"]').forEach((button) => button.remove());
}
function commands(...buttons: string[]) {
  return '<div class="actions decision-actions">' + buttons.join("") + "</div>";
}
function activateRun(run: api.Snapshot) {
  select("#open-results").hidden = false;
  if (!sharedRun && session.active !== run.run_id) {
    retry = undefined;
    retire(
      "retry",
      "reload-head",
      "accept",
      "refer",
      "preview",
      "publish",
      "cancel-preview",
      "frost",
      "latest",
    );
    session.active = run.run_id;
    save();
  }
  select("#set-caption").textContent = "Учебный комплект · " + runLabel(run);
}
function showRun(run: api.Snapshot) {
  activateRun(run);
  setSnapshots(allRuns(), run);
  setView("conversation");
}
async function remember(id: string, signal: AbortSignal) {
  let snapshot = runs.get(id);
  if (!snapshot) {
    snapshot = await api.loadRun(id, signal);
    signal.throwIfAborted();
    runs.set(id, snapshot);
  }
  return snapshot;
}
type Job = (signal: AbortSignal) => Promise<void>;
async function perform(label: string, job: Job) {
  if (controller) return;
  retire("retry", "reload-head");
  const owner = (controller = new AbortController());
  const indicator = thinking(label);
  setBusy(true);
  retry = undefined;
  try {
    await job(owner.signal);
  } catch (error) {
    if (owner.signal.aborted) return;
    const message = error instanceof Error ? error.message : "Не удалось завершить запрос.";
    if (error instanceof api.RequestError && error.status === 409 && session.base) {
      proposed = undefined;
      retire("publish", "cancel-preview");
      agentSays(
        "<h2>Комплект уже изменился</h2><p>" +
          e(message) +
          "</p>" +
          commands(action("reload-head", "Открыть актуальную сверку", true)),
      );
    } else {
      retry = () => void perform(label, job);
      agentSays(
        "<h2>Не удалось завершить запрос</h2><p>" +
          e(message) +
          "</p>" +
          commands(action("retry", "Повторить запрос", true), action("restart", "Начать заново")),
      );
    }
  } finally {
    indicator.remove();
    if (controller === owner) {
      controller = null;
      setBusy(false);
    }
  }
}
function nextActions(run: api.Snapshot, f: api.Finding) {
  const decision = api.lastDecision(run, f.case_id);
  if (sharedRun) return commands(action("results", "Результаты сверки", true));
  if (run.run_id === session.frost) {
    return commands(
      ...(decision?.action !== "referred"
        ? [action("refer", "Передать эксперту", f.expert_review?.required || f.verdict === "needs_expert")]
        : []),
      action("files", "Посмотреть комплект"),
      action("restart", "Пройти демо сначала"),
    );
  }
  if (run.run_id === session.revised)
    return commands(
      action("frost", session.frost ? "Открыть комплект «Иней»" : "Проверить комплект «Иней»", true),
    );
  if (run.run_id !== revisionBase()?.run_id || session.revised)
    return commands(action("latest", "Открыть актуальную сверку", true));
  if (proposed) return commands(action("publish", "Применить новую редакцию", true));
  if (decision || (f.verdict === "compatible" && !f.expert_review?.required))
    return commands(action("preview", "Проверить новую редакцию P84", true));
  return choices(f);
}
function report(run: api.Snapshot) {
  const f = primary(run);
  const warnings = diagnostics(run.report);
  if (!f) {
    agentSays(
      "<h2>Сверка завершена</h2><p>Агент не вернул пунктов для проверки.</p>" +
        warnings +
        commands(action("files", "Посмотреть документы")),
    );
    return;
  }
  const pack = runLabel(run).split(" · ")[0];
  const title =
    f.verdict === "needs_expert"
      ? "Для «" + pack + "» нужен дополнительный источник"
      : f.recommended_months != null
        ? "Срок проверки для «" + pack + "» — " + months(f.recommended_months)
        : verdictText(f);
  const sibling = run.report.findings
    .filter((row) => row !== f)
    .map((row) => relatedFinding(row, run.run_id))
    .join("");
  const note =
    run.index_status === "pending"
      ? "<p>Поисковый индекс ещё не готов. Сверка документов завершена.</p>"
      : "";
  const decision = api.lastDecision(run, f.case_id);
  const receipt = decision
    ? "<p><strong>" +
      e(decision.action === "referred" ? "Вы сохранили вопрос эксперту" : decisionLabels[decision.action]) +
      "</strong> · " +
      e(f.case_id) +
      ". Решение записано в серверный журнал.</p>"
    : f.verdict === "compatible"
      ? ""
      : "<p>Решение по этому пункту появится в журнале сверки.</p>";
  agentSays(
    "<h2>" +
      e(title) +
      "</h2>" +
      findingCard(f, run.run_id) +
      sibling +
      advice(f) +
      warnings +
      note +
      receipt +
      nextActions(run, f),
  );
}
function analyzeCedar() {
  if (session.base || controller) return;
  void perform("Сверяю инструкцию, регламент и приложение…", async (signal) => {
    const ref = await api.createSet("Кедр", cedar, operation("cedar"), signal);
    const run = await remember(ref.run_id, signal);
    signal.throwIfAborted();
    session.base = run.run_id;
    save();
    retire("analyze");
    showRun(run);
    report(run);
  });
}
function savedInChat(run: api.Snapshot, event: api.DecisionEvent) {
  if (currentRun()?.run_id !== run.run_id) return;
  retire("accept", "refer", "preview", "frost", "latest", "results");
  const f = primary(run);
  const body = event.action === "referred" ? event.question : event.after_text;
  agentSays(
    "<h2>" +
      e(event.action === "accepted" ? "Решение о правке сохранено" : decisionLabels[event.action]) +
      "</h2><p>" +
      e(body) +
      "</p><p>" +
      e(event.case_id) +
      " · Записано в журнал решений.</p>" +
      (f ? nextActions(run, f) : ""),
  );
}
function decide(kind: "accepted" | "referred") {
  const run = currentRun();
  if (!run || controller) return;
  const f = primary(run);
  if (!f) return;
  const c = run.journal.cases.find((item) => item.case_id === f.case_id);
  if (!c?.actions.includes(kind) || api.lastDecision(run, f.case_id)?.action === kind) return;
  const request = prepareDecision(run, f.case_id, kind);
  userSays((kind === "accepted" ? "Принять правку" : "Передать эксперту") + " · " + f.case_id);
  void perform("Сохраняю решение редактора…", async (signal) => {
    try {
      const event = await saveDecision(run, request, signal);
      savedInChat(run, event);
    } catch (err) {
      if (!(err instanceof api.RequestError) || err.status !== 409) throw err;
      run.journal = await api.loadJournal(run.run_id, signal);
      signal.throwIfAborted();
      retire("accept", "refer");
      agentSays("<p>" + e(err.message) + "</p>" + commands(action("results", "Посмотреть журнал", true)));
    }
  });
}
function previewRevision() {
  const base = revisionBase();
  if (!base || session.revised || controller) return;
  void perform("Проверяю, что изменит редакция 4…", async (signal) => {
    const preview = await api.previewRevision(base, nextAppendix, signal);
    signal.throwIfAborted();
    proposed = preview;
    retire("preview", "publish");
    const rows =
      preview.cards.map(changeSummary).join("") || "<p>Выводы по проверенным пунктам не изменятся.</p>";
    agentSays(
      "<h2>Предпросмотр новой редакции</h2><p>Сверка показывает последствия замены приложения P84. Новая редакция будет сохранена после подтверждения.</p>" +
        rows +
        diagnostics(preview) +
        commands(
          action("publish", "Применить новую редакцию", true),
          action("cancel-preview", "Оставить прежнюю"),
        ),
    );
  });
}
function revisionReport(run: api.Snapshot) {
  const base = runs.get(run.parent_run_id || "");
  const details = run.cards
    .map((c) => {
      const current = c.after
        ? findingCard(c.after, run.run_id) + advice(c.after)
        : "<p>Пункт снят в новой редакции.</p>";
      const old =
        c.before && base
          ? '<details class="score-help"><summary>Основание до изменения</summary>' +
            sourceButtons(base.run_id, c.before.evidence) +
            "</details>"
          : "";
      return changeSummary(c) + current + old;
    })
    .join("");
  agentSays(
    "<h2>Результат сверки после обновления P84</h2>" +
      (details || "<p>Новая редакция сохранена. Выводы по пунктам остались прежними.</p>") +
      diagnostics(run.report) +
      commands(
        action("frost", session.frost ? "Открыть комплект «Иней»" : "Проверить комплект «Иней»", true),
      ),
  );
}
function publish() {
  const base = revisionBase();
  if (!base || !proposed || session.revised || controller) return;
  void perform("Сохраняю новую редакцию и сверяю документы…", async (signal) => {
    const ref = await api.publishRevision(base, nextAppendix, operation("replace:" + base.run_id), signal);
    const run = await remember(ref.run_id, signal);
    signal.throwIfAborted();
    proposed = undefined;
    session.revised = run.run_id;
    save();
    retire("publish", "preview", "cancel-preview");
    showRun(run);
    revisionReport(run);
    void refreshNotices();
  });
}
function analyzeFrost() {
  if (!session.revised || controller) return;
  if (session.frost) {
    openLatest();
    return;
  }
  void perform("Проверяю документы изделия «Иней»…", async (signal) => {
    const ref = await api.createSet("Иней", frost, operation("frost"), signal);
    const run = await remember(ref.run_id, signal);
    signal.throwIfAborted();
    session.frost = run.run_id;
    save();
    retire("frost");
    showRun(run);
    report(run);
  });
}
function openLatest() {
  const run = latestRun();
  if (!run || controller) return;
  showRun(run);
  if (run.run_id === session.revised) revisionReport(run);
  else report(run);
}
function refreshHead() {
  const base = revisionBase();
  if (!base) return;
  void perform("Открываю последнюю опубликованную сверку…", async (signal) => {
    const sets = await api.loadSets(signal);
    const head = sets.items.find((s) => s.set_id === base.set_id);
    if (!head) throw Error("Этот комплект больше не доступен.");
    const run = await remember(head.run_id, signal);
    signal.throwIfAborted();
    if (run.run_id !== base.run_id) {
      session.rebase = run.run_id;
    }
    save();
    proposed = undefined;
    retire("publish", "cancel-preview", "preview");
    showRun(run);
    agentSays(
      "<h2>Актуальная сверка открыта</h2><p>Можно ещё раз проверить, что замена P84 изменит в опубликованном комплекте.</p>" +
        diagnostics(run.report) +
        commands(action("preview", "Повторить предпросмотр", true)),
    );
    void refreshNotices();
  });
}

function renderAlerts(loadError = false) {
  const count = alerts.filter((item) => !item.read_at).length;
  const badge = select("#alert-count");
  badge.hidden = count === 0;
  badge.textContent = String(count);
  select("#bell").setAttribute("aria-label", count ? "Уведомления, непрочитанных: " + count : "Уведомления");
  select("#notice-list").innerHTML =
    alerts
      .map(
        (n) =>
          `<button class="notice-item${n.read_at ? "" : " unread"}" data-notice="${e(n.id)}"><strong>${e(n.source_file || n.case_id)} · пункт ${e(n.section_id)}</strong><span>После обновления документов изменился результат сверки. Открыть карточку.</span></button>`,
      )
      .join("") +
    (loadError
      ? "<p>Не удалось обновить уведомления.</p>" + action("alerts", "Повторить")
      : alerts.length
        ? ""
        : '<p class="notice-empty">Уведомлений пока нет. Здесь появятся пункты, которые нужно проверить после обновления документов.</p>');
}
async function refreshNotices() {
  const version = ++notificationsLoad;
  const sets = new Set(allRuns().map((run) => run.set_id));
  if (!sets.size) {
    alerts = [];
    renderAlerts();
    return;
  }
  try {
    const data = await api.fetchNotices(AbortSignal.timeout(15000));
    if (version !== notificationsLoad) return;
    alerts = data.items.filter((item) => sets.has(item.set_id));
    renderAlerts();
  } catch {
    if (version === notificationsLoad) renderAlerts(true);
  }
}
function openNotice(id: string) {
  const note = alerts.find((n) => n.id === id);
  if (!note || controller) return;
  select("#notices").hidePopover();
  void perform("Открываю изменённый пункт…", async (signal) => {
    const run = await remember(note.run_id, signal);
    const card = await api.fetchCard(note.run_id, note.case_id, signal);
    signal.throwIfAborted();
    const oldRun = !card.after && run.parent_run_id ? await remember(run.parent_run_id, signal) : undefined;
    signal.throwIfAborted();
    showRun(run);
    const fileRun = card.after ? run : oldRun;
    const f = card.after || card.before;
    const message = agentSays(
      "<h2>Пункт из уведомления</h2>" +
        changeSummary(card) +
        (f && fileRun ? findingCard(f, fileRun.run_id) : "") +
        (f ? nextActions(run, f) : ""),
    );
    const evidence = f && target(f);
    if (evidence) {
      if (fileRun) void openDocument(fileRun, evidence.source_file || evidence.doc_id, evidence.section_id);
    }
    message.querySelector<HTMLElement>("[data-case]")?.focus({ preventScroll: true });
    if (!note.read_at) {
      const read = await api.readNotice(id, signal);
      signal.throwIfAborted();
      note.read_at = read.read_at;
      void refreshNotices();
    }
  });
}
function showFiles() {
  if (currentRun()) {
    setView("library");
    select("#library-list").querySelector<HTMLElement>("button")?.focus();
    return;
  }
  const options = cedar
    .map(
      (file, i) =>
        `<button class="doc-tile" data-sample="${i}"><span class="doc-icon"><span class="icon">${icon("file")}</span></span><span class="doc-info"><strong>${e(file.text.split("\n")[0])}</strong><small>${e(file.name)}</small></span></button>`,
    )
    .join("");
  openDialog(
    "Учебные документы",
    "Комплект «Кедр»",
    '<p class="dialog-copy">Инструкция задаёт срок проверки. Регламент и приложение помогут проверить, какой срок действует для исполнения Б. Эти три файла поступят агенту при сверке.</p>' +
      options +
      commands(action("attach", "Прикрепить 3 документа", true)),
  );
}
function showSample(sample: Sample) {
  openDialog(
    "Учебный документ",
    sample.name,
    '<blockquote class="original-text">' +
      e(sample.text) +
      "</blockquote>" +
      action("files", "К списку файлов"),
  );
}
function about() {
  openDialog(
    "Lumo · Сборщик правок",
    "Как пройти демо",
    '<p class="dialog-copy">Спросите Lumo, как часто проверять «Кедр». Python-агент сверит три учебных файла. В ответе можно открыть цитату и сохранить своё решение, а затем проверить новую редакцию приложения.</p><p class="dialog-copy">Во втором комплекте, «Иней», одного документа не хватает. Вопрос эксперту сохраняется в журнале сверки на сервере.</p>' +
      action("close", "К первому вопросу"),
  );
}
function restart() {
  sharedRun = undefined;
  const url = new URL(location.href);
  url.searchParams.delete("run");
  history.replaceState(null, "", url);
  select("#open-results").hidden = true;
  controller?.abort();
  controller = null;
  retry = undefined;
  proposed = undefined;
  notificationsLoad++;
  session = empty();
  save();
  runs.clear();
  alerts = [];
  resetReader();
  renderAlerts();
  resetShell();
}
function confirmRestart() {
  openDialog(
    "Учебное демо",
    "Начать новый диалог?",
    '<p class="dialog-copy">Начнётся новый диалог. Опубликованные сверки и журнал решений останутся на сервере.</p>' +
      commands(action("reset", "Начать сначала", true), action("close", "Продолжить диалог")),
  );
}
function answer(text: string) {
  if (controller) return;
  userSays(text);
  if (/начать (сначала|заново)|сбро(с|сить)/i.test(text)) {
    confirmRestart();
    return;
  }
  const run = currentRun();
  if (!run) {
    if (/срок|свер|сравн|инструкц|документ|прове[рь]|кедр|месяц/i.test(text)) {
      analyzeCedar();
      return;
    }
    agentSays(
      "<h2>Как часто нужно проверять «Кедр»?</h2><p>Я могу сверить срок в инструкции с правилами в регламенте и приложении. Нажмите «Проверить срок», чтобы запустить анализ учебного комплекта.</p>" +
        commands(action("analyze", "Проверить срок", true)),
    );
    return;
  }
  const address = text.match(/\b[A-Z]+\d+\/\d+(?:\.\d+)*/i)?.[0];
  const f = address
    ? run.report.findings.find((item) => item.case_id.toLowerCase() === address.toLowerCase())
    : primary(run);
  if (address && !f) {
    agentSays(
      "<p>В открытой сверке нет пункта " + e(address) + ". Выберите его комплект в списке документов.</p>",
    );
    return;
  }
  if (!f) {
    report(run);
    return;
  }
  const explain = /почему|эксперт|оценк|индекс|балл|порог|основан|скоринг/i.test(text);
  const citations = /источник|цитат|пункт|документ/i.test(text);
  let body = explain
    ? advice(f)
    : citations
      ? "<p>По этим ссылкам откроются пункты именно той редакции, которую проверил агент.</p>"
      : /срок|провер|месяц|сверк/i.test(text)
        ? findingCard(f, run.run_id)
        : "<p>В этом чате можно посмотреть срок из текущей сверки, спросить, почему нужен эксперт, или открыть пункт документа.</p>";
  if (explain || citations) body += sourceButtons(run.run_id, f.evidence);
  if (f !== primary(run)) {
    agentSays(body);
    return;
  }
  retire("accept", "refer", "preview", "frost", "publish");
  agentSays(body + nextActions(run, f));
}
function start(text: string) {
  if (session.opened) return;
  session.opened = true;
  save();
  openChat();
  answer(text);
}
async function restore(signal: AbortSignal) {
  for (const id of [session.base, session.rebase, session.revised, session.frost])
    if (id) await remember(id, signal);
  signal.throwIfAborted();
  const run = currentRun();
  if (run) {
    showRun(run);
    if (run.run_id === session.revised) revisionReport(run);
    else report(run);
    void refreshNotices();
  } else
    agentSays(
      "<p>Учебный комплект готов к сверке.</p>" + commands(action("analyze", "Проверить срок", true)),
    );
}
const actions: Record<string, () => void> = {
  results: () => {
    const run = currentRun();
    if (run) void openResults(run);
  },
  files: showFiles,
  about,
  attach: () => {
    select("#attach-label").textContent = "3 документа";
    dialog.close();
    (session.opened ? reply : entry).focus();
  },
  close: () => dialog.close(),
  restart: confirmRestart,
  reset: restart,
  analyze: analyzeCedar,
  accept: () => decide("accepted"),
  refer: () => decide("referred"),
  preview: previewRevision,
  publish,
  frost: analyzeFrost,
  latest: openLatest,
  "cancel-preview": () => {
    if (controller || !proposed) return;
    proposed = undefined;
    const needsRefresh = Boolean(retry);
    retry = undefined;
    retire("publish", "cancel-preview", "retry");
    if (needsRefresh) {
      refreshHead();
      return;
    }
    agentSays(
      "<p>Прежняя редакция остаётся действующей.</p>" +
        commands(action("preview", "Проверить новую редакцию P84")),
    );
  },
  "retry-source": retrySource,
  "reload-head": refreshHead,
  retry: () => retry?.(),
  alerts: () => void refreshNotices(),
};
document.addEventListener("click", (event) => {
  const button = event.target instanceof Element ? event.target.closest("button") : null;
  if (!button) return;
  const d = button.dataset;
  if (d.notice) openNotice(d.notice);
  else if (d.view) setView(d.view);
  else if (d.run && d.doc) {
    const run = runs.get(d.run);
    if (!run) return;
    if (run.run_id !== session.active) {
      if (controller) return;
      activateRun(run);
      report(run);
    }
    const caseId = button.closest<HTMLElement>("[data-case]")?.dataset.case;
    void openDocument(
      run,
      d.doc,
      d.section,
      button,
      d.version,
      caseId ? { caseId } : undefined,
    );
  } else if (d.sample !== undefined) {
    const sample = cedar[Number(d.sample)];
    if (sample) showSample(sample);
  } else if (d.action && Object.hasOwn(actions, d.action)) actions[d.action]();
});
select("#notices").addEventListener("toggle", () => {
  const open = select("#notices").matches(":popover-open");
  select("#bell").setAttribute("aria-expanded", String(open));
  if (open) void refreshNotices();
});
select("#document-reader").addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    event.preventDefault();
    backToConversation();
  }
});
document.addEventListener("change", (event) => {
  const picker = event.target;
  if (!(picker instanceof HTMLSelectElement) || picker.id !== "library-pack") return;
  const run = runs.get(picker.value);
  if (!run) return;
  if (controller) {
    picker.value = currentRun()?.run_id || "";
    return;
  }
  activateRun(run);
  setSnapshots(allRuns(), run);
  report(run);
  select("#library-pack").focus();
});
bindComposer(select<HTMLFormElement>("#entry-form"), entry, select<HTMLButtonElement>("#first-send"), start);
bindComposer(select<HTMLFormElement>("#reply-form"), reply, select<HTMLButtonElement>("#reply-send"), answer);
resetReader();
renderAlerts();
select("#open-results").addEventListener("click", actions.results);
bindResults(savedInChat, (run, ev, caseId) => {
  void openDocument(
    run,
    ev.source_file || ev.doc_id,
    ev.section_id,
    select<HTMLButtonElement>("#open-results"),
    ev.version,
    { caseId, evidence: ev },
  );
});
const requestedRun = new URLSearchParams(location.search).get("run");
if (requestedRun) {
  openChat(false);
  void perform("Открываю сохранённую сверку…", async (signal) => {
    if (!z.uuid().safeParse(requestedRun).success) throw Error("Ссылка на сверку некорректна.");
    const run = await remember(requestedRun, signal);
    signal.throwIfAborted();
    sharedRun = run;
    showRun(run);
    report(run);
    void openResults(run);
  });
} else if (session.opened) {
  openChat(false);
  void perform("Открываю сохранённые результаты сверки…", restore);
} else if (new URLSearchParams(location.search).get("preview") === "chat")
  start("Какой срок проверки у «Кедра»?");
