import { newOperationId } from "./operation-id";
import { bindTutorial } from "./tutorial";
import { guidedSubject, leaveGuided, showGuided, syncGuidedWording } from "./guided-review";
import { z } from "zod";
import * as api from "./agent";
import { bindResults, openResults } from "./results";
import { attachFiles, openUpload } from "./upload";
import { refreshJournal } from "./editorial";
import { cedar, frost, nextAppendix, type Sample } from "./fixtures";
import {
  advice,
  changeSummary,
  diagnostics,
  emptyReport,
  docTitle,
  findingCard,
  explainFinding,
  months,
  relatedFinding,
  sourceButtons,
  verdictText,
} from "./presentation";
import { backToConversation, openDocument, resetReader, retrySource, runLabel, setSnapshots } from "./reader";
import {
  action,
  agentSays,
  bindComposer,
  closeDetail,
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
const route = new URLSearchParams(location.search);
const requestedRun = route.get("run");
let demoMode = route.get("demo") === "1" && !requestedRun;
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
let session = demoMode ? readSession() : empty();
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
  const id = (session.operations["deepseek:" + key] ||= newOperationId());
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
function documentLinks(run: api.Snapshot) {
  return '<div class="chat-links">' + action("files", "Все документы", false, run.run_id) +
    action("results", "Результаты сверки", false, run.run_id) + "</div>";
}
function commands(...buttons: string[]) {
  return '<div class="actions decision-actions">' + buttons.join("") + "</div>";
}
function activateRun(run: api.Snapshot) {
  if (currentRun()?.run_id !== run.run_id) {
    leaveGuided();
    const url = new URL(location.href);
    url.searchParams.delete("review");
    history.replaceState(null, "", url);
  }
  select("#report-actions").hidden = false;
  const format = select<HTMLSelectElement>("#chat-format");
  const download = select<HTMLAnchorElement>("#chat-download");
  const updateDownload = () => {
    download.href = "/api/runs/" + encodeURIComponent(run.run_id) + "/export/" + format.value;
  };
  format.onchange = updateDownload;
  updateDownload();
  if (sharedRun && sharedRun.run_id !== run.run_id) {
    sharedRun = run;
    history.replaceState(null, "", "?chat=1&run=" + encodeURIComponent(run.run_id));
  }
  if (!sharedRun && session.active !== run.run_id) {
    retry = undefined;
    retire(
      "retry",
      "reload-head",
      "preview",
      "publish",
      "cancel-preview",
      "frost",
      "latest",
    );
    session.active = run.run_id;
    save();
  }
  const count = run.files.length;
  const plural = new Intl.PluralRules("ru").select(count);
  const files = plural === "one" ? "файл" : plural === "few" ? "файла" : "файлов";
  select("#set-caption").textContent = (run.set_name || "Комплект") + " · " + count + " " + files;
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
    if (demoMode && error instanceof api.RequestError && error.status === 409 && session.base) {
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
          commands(action("retry", "Повторить запрос", true),
            !demoMode && !currentRun() ? action("upload", "Загрузить свой комплект") : action("restart", "Начать заново")),
      );
    }
  } finally {
    indicator.remove();
    if (controller === owner) {
      if (thread.children.length === 2 && thread.firstElementChild?.matches(".user-message")) {
        select("#chat-scroll").scrollTop = 0;
      }
      controller = null;
      setBusy(false);
    }
  }
}
function nextActions(run: api.Snapshot, f: api.Finding) {
  const decision = api.lastDecision(run, f.case_id);
  if (sharedRun) return commands(action("results", "Результаты сверки", true, run.run_id),
    ...(run.report.comparison ? [action("upload-revision", "Загрузить новую редакцию")] : []));
  if (run.run_id === session.frost) {
    return commands(
      ...(!decision
        ? [action("results", "Разобрать пункт", true, run.run_id)]
        : []),
      action("files", "Посмотреть комплект", false, run.run_id),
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
  return commands(action("results", "Разобрать правки", true, run.run_id));
}
function dialogFinding(run: api.Snapshot, f: api.Finding) {
  const title = !f.evidence.length || f.expert_review?.required || f.verdict === "needs_expert"
    ? "Нужно уточнить требование"
    : f.recommended_months != null ? months(f.recommended_months) : verdictText(f);
  const review = `<button type="button" class="action primary" data-open-case="${e(f.case_id)}" data-run="${e(run.run_id)}"
    aria-haspopup="dialog" aria-controls="results">Рассмотреть ${f.verdict === "conflict" ? "правку" : "пункт"}</button>`;
  const mainEvidence = f.evidence.filter(ev => ev.role === "target_instruction" ||
    ev.role === "general_requirement" || ev.role === "exception");
  const visible = mainEvidence.length ? mainEvidence : f.evidence.slice(0, 2);
  const other = f.evidence.filter(ev => !visible.includes(ev));
  return `<div class="dialog-finding" data-case="${e(f.case_id)}"><h2>${e(title)}</h2>
    <p>${e(explainFinding(f))}</p>${visible.length ? sourceButtons(run.run_id, visible) : ""}
    ${other.length ? `<details class="other-sources"><summary>Дополнительные источники · ${other.length}</summary>${sourceButtons(run.run_id, other)}</details>` : ""}
    <div class="actions">${review}</div></div>`;
}
function report(run: api.Snapshot) {
  const f = primary(run);
  if (!f) {
    agentSays(
      "<h2>Сверка завершена</h2>" + emptyReport(run.report, run.run_id, "chat") +
        commands(action("files", "Посмотреть документы", false, run.run_id), ...(run.report.comparison ? [action("upload-revision", "Загрузить новую редакцию")] : [])),
    );
    return;
  }
  const actionable = run.journal.cases.some(item => item.actions.length > 0);
  if (!actionable) {
    agentSays(dialogFinding(run, f) + documentLinks(run));
    return;
  }
  showGuided(run, {
    extras: finding => reviewExtras(run, finding),
    finish: () => {
      const receipt = api.lastDecision(run, f.case_id);
      const note = receipt?.action === "referred" ? "<p>Вы сохранили вопрос эксперту</p>" : "";
      return note + (demoMode ? nextActions(run, f) : "");
    },
  });
}

function reviewExtras(run: api.Snapshot, finding: api.Finding) {
  if (!demoMode) {
    return "";
  }
  const related = run.report.findings.filter(row => row !== finding).map(row => relatedFinding(row, run.run_id)).join("");
  const note = run.index_status === "pending" ? "<p>Поисковый индекс ещё не готов. Сверка документов завершена.</p>" : "";
  return sourceButtons(run.run_id, finding.evidence) + diagnostics(run.report, run.run_id) + note + related;
}

function analyzeCedar() {
  if (!demoMode || session.base || controller) return;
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
function savedWording(text: string) {
  const match = /^Объект\s+([^.!?\n]+)\.\s*(?:Исполнение\s+([^.!?\n]+)\.\s*)?Интервал контроля:\s*([^.!?\n]+)\.\s*Основание:\s*(.+?)\.?$/iu.exec(text.trim());
  if (!match) return `<blockquote>${e(text)}</blockquote>`;
  const [, object, variant, interval, basis] = match;
  return `<dl class="receipt-fields">
    <div class="receipt-interval"><dt>Интервал контроля</dt><dd>${e(interval)}</dd></div>
    <div><dt>Объект</dt><dd>${e(object)}</dd></div>
    ${variant ? `<div><dt>Исполнение</dt><dd>${e(variant)}</dd></div>` : ""}
    <div><dt>Основание</dt><dd>${e(basis)}</dd></div>
  </dl>`;
}
function savedInChat(run: api.Snapshot, event: api.DecisionEvent) {
  syncGuidedWording(run, event.case_id);
  const guided = guidedSubject(run);
  if (currentRun()?.run_id === run.run_id && guided) {
    if (guided.case_id === event.case_id) showGuided(run);
    return;
  }
  if (currentRun()?.run_id !== run.run_id) return;
  retire("preview", "frost", "latest");
  const f = primary(run);
  const titles: Record<api.DecisionAction, string> = {
    accepted: "Правка принята",
    rejected: "Правка отклонена",
    modified: "Ваша формулировка сохранена",
    referred: "Вопрос эксперту сохранён",
  };
  const referred = event.action === "referred";
  const label = referred ? "Вопрос эксперту" : event.action === "rejected" ? "Формулировка после отказа" : "Сохранённая формулировка";
  const text = referred ? event.question : event.after_text;
  agentSays(
    `<div class="reply-bubble decision-receipt">
      <p class="receipt-address">${e(docTitle(event.doc_id))} · пункт ${e(event.section_id)}</p>
      <h2>${titles[event.action]}</h2>
      ${text ? `<p class="receipt-label">${label}</p>${referred ? `<blockquote>${e(text)}</blockquote>` : savedWording(text)}` : ""}
    </div>` + (f ? nextActions(run, f) : ""),
  );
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
      diagnostics(run.report, run.run_id) +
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
    base.journal.head_id = run.run_id;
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
        diagnostics(run.report, run.run_id) +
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
    message.querySelector<HTMLElement>("[data-case]")?.focus({ preventScroll: true });
    if (!note.read_at) {
      const read = await api.readNotice(id, signal);
      signal.throwIfAborted();
      note.read_at = read.read_at;
      void refreshNotices();
    }
  });
}
function startGuided(run: api.Snapshot) {
  if (controller) return;
  showRun(run);
  const url = new URL(location.href);
  url.searchParams.set("chat", "1");
  if (!demoMode) url.searchParams.set("run", run.run_id);
  url.searchParams.set("review", "1");
  history.replaceState(null, "", url);
  leaveGuided();
  void perform("Открываю решения по пунктам…", async signal => {
    await refreshJournal(run, signal);
    signal.throwIfAborted();
    showGuided(run);
  });
}
let documentsOrigin: HTMLElement | null = null;
function showFiles() {
  if (currentRun()) {
    documentsOrigin = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setView("library");
    select<HTMLElement>("#library-title").focus();
    return;
  }
  if (!demoMode) {
    openUpload();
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
      commands(action("attach", "Прикрепить 3 документа", true), action("upload", "Загрузить свой комплект")),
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
function restart() {
  select<HTMLDialogElement>("#results").close();
  leaveGuided();
  sharedRun = undefined;
  const homeUrl = new URL(".", location.href);
  if (demoMode) homeUrl.searchParams.set("demo", "1");
  history.replaceState(null, "", homeUrl);
  select("#report-options").hidePopover();
  select("#report-actions").hidden = true;
  select("#set-caption").textContent = "Документы";
  controller?.abort();
  controller = null;
  retry = undefined;
  proposed = undefined;
  notificationsLoad++;
  session = empty();
  save();
  runs.clear();
  alerts = [];
  select("#set-caption").textContent = "Документы для сверки";
  resetReader();
  renderAlerts();
  resetShell();
}
function confirmRestart() {
  openDialog(
    "Lumo",
    "Начать новый диалог?",
    '<p class="dialog-copy">Начнётся новый диалог. Опубликованные сверки и журнал решений останутся на сервере.</p>' +
      commands(action("reset", "Начать сначала", true), action("close", "Продолжить диалог")),
  );
}
function openCurrentCorpus(question: string) {
  void perform("Открываю текущий корпус документов…", async (signal) => {
    const ref = await api.loadCurrentCorpus(signal).catch((error: unknown) => {
      if (error instanceof api.RequestError && error.status === 404) return null;
      throw error;
    });
    signal.throwIfAborted();
    if (!ref) {
      agentSays('<div class="reply-bubble"><p class="lumo-welcome">Загрузите документы для сверки</p>' +
        '<p>Я сравню файлы и покажу, где расходятся требования.</p></div>' +
        commands(action("upload", "Загрузить свой комплект", true)));
      return;
    }
    const run = await remember(ref.run_id, signal);
    signal.throwIfAborted();
    sharedRun = run;
    history.replaceState(null, "", "?chat=1&run=" + encodeURIComponent(run.run_id));
    showRun(run);
    await replyInRun(run, question, signal);
    void refreshNotices();
  });
}
function answer(text: string) {
  if (controller) return;
  userSays(text);
  if (/начать (сначала|заново)|сбро(с|сить)/i.test(text)) {
    confirmRestart();
    return;
  }
  const lookup = text.match(/^(?:найди(?:те)?|поищи(?:те)?|поиск)\s+(?:в|по)\s+(?:реестр[еу]|корпус[еу])(?:\s*[:—-]\s*|\s+)(.+)$/is);
  if (!demoMode && lookup) {
    void perform("Ищу страницы в реестре…", async (signal) => {
      const { items } = await api.searchCorpus(lookup[1].trim(), signal);
      signal.throwIfAborted();
      agentSays(items.length ? "<h2>Страницы из реестра</h2>" + items.map(row => {
        const label = e(row.source_filename + " · " + (row.address.page ? "стр. " + row.address.page : row.locator_key));
        const source = row.source_url && /^https?:\/\//i.test(row.source_url)
          ? '<a href="' + e(row.source_url + (row.address.page ? "#page=" + row.address.page : "")) +
            '" target="_blank" rel="noopener noreferrer">' + label + "</a>" : label;
        return "<details><summary>" + source + "</summary><blockquote>" + e(row.text) + "</blockquote></details>";
      }).join("") : "<p>По этому адресу в текущем реестре нет страницы.</p>");
    });
    return;
  }
  const run = currentRun();
  if (!run) {
    if (!demoMode) {
      openCurrentCorpus(text);
      return;
    }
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
  if (/^(?:покажи(?:те)?\s+)?результаты(?: сверки)?[?.!\s]*$/i.test(text.trim())) {
    startGuided(run);
    return;
  }
  void replyInRun(run, text, undefined, guidedSubject(run));
}
async function replyInRun(run: api.Snapshot, text: string, signal?: AbortSignal, subject?: api.Finding) {
  if (/оригинал|исходник|прочита[йть]|откр(?:ой|ыть).*файл|покажи.*страниц/i.test(text)) {
    const query = text.toLowerCase();
    const named = run.files.filter(file => [file.name, file.original_name]
      .some(name => name && query.includes(name.toLowerCase())));
    const matches = named.length ? named : run.files.filter(file => [file.doc_id, file.title,
      file.doc_id?.match(/\d{4}-\d{4}(?:R\d+)?/i)?.[0]]
      .some(value => value && query.includes(value.toLowerCase())));
    const selected = matches.length === 1 ? matches[0] : run.files.length === 1 ? run.files[0] : undefined;
    if (!selected) {
      agentSays("<p>Выберите исходный файл этой сверки.</p>" + fileButtons(run, matches.length ? matches : run.files));
      return;
    }
    const number = query.match(/(?:страниц[а-я]*|стр\.|page)\s*(\d+)/i)?.[1];
    const read = async (active: AbortSignal) => {
      const result = await api.originalExcerpt(run.run_id, selected.name, number ? Number(number) : undefined, active);
      active.throwIfAborted();
      const address = selected.name + (result.page ? " · стр. " + result.page : "");
      agentSays("<p>" + e(address) + "</p>" + pageReadingNote(result) + "<blockquote>" + e(result.text || "В оригинале нет извлекаемого текста.") +
        "</blockquote>" + (result.truncated ? "<p>Показаны первые 16 000 символов.</p>" : "") +
        '<a href="/api' + e(api.sourcePath(run.run_id, selected.name)) + '" download>Скачать оригинал</a>');
    };
    if (signal) await read(signal);
    else await perform("Читаю исходный документ…", read);
    return;
  }
  const greeting = /^(?:привет(?:ствую)?|здравствуй(?:те)?|добрый (?:день|вечер)|доброе утро|hello)[!,.\s]*$/i.test(text.trim());
  const documentList = /(?:какие|покажи(?:те)?|перечисли(?:те)?|список)\s+(?:есть\s+|все\s+)?(?:документ|файл|источник)|что (?:есть )?в (?:корпусе|комплекте)|^(?:документы|файлы|источники)[?.!\s]*$/i.test(text.trim());
  if (!demoMode && (!text || greeting || documentList)) {
    const uploads = run.report.comparison?.uploads;
    const files = uploads ? run.files.filter(file => uploads.includes(file.name)) : run.files;
    const date = run.analysis_date.split("-").reverse().join(".");
    agentSays(
      `<div class="reply-bubble pack-summary${!text || greeting ? " lumo-welcome" : ""}">
        ${greeting ? "<p>Здравствуйте!</p>" : ""}
        <p><strong>Открыт комплект</strong> «${e(runLabel(run))}»</p>
        <p><strong>${uploads ? "Загружено файлов" : "Файлов"}</strong>: ${files.length}</p>
        <p><strong>Дата сверки</strong> — <time datetime="${e(run.analysis_date)}">${e(date)}</time></p>
      </div>` +
      (documentList ? fileButtons(run, files.slice(0, 5)) : "") +
      documentLinks(run),
    );
    return;
  }
  const address = text.match(/\b[A-Z]+\d+\/\d+(?:\.\d+)*/i)?.[0];
  const f = address
    ? run.report.findings.find((item) => item.case_id.toLowerCase() === address.toLowerCase())
    : subject || primary(run);
  if (address && !f) {
    agentSays(
      "<p>В результатах сверки «" + e(runLabel(run)) + "» нет пункта " + e(address) +
      ". Можно открыть оригинал и посмотреть текст пункта.</p>" + commands(action("files", "Все документы", false, run.run_id)),
    );
    return;
  }
  if (!f) {
    if (demoMode) report(run);
    else agentSays(
      '<div class="reply-bubble"><h2>Сверка комплекта «' + e(runLabel(run)) + "»</h2><p>" +
      e(run.report.coverage?.empty_reason || "Агент не нашёл требований, которые можно сопоставить.") + "</p></div>" +
      documentLinks(run),
    );
    return;
  }
  const explain = /почему|эксперт|оценк|индекс|балл|порог|основан|скоринг/i.test(text);
  const citations = /источник|цитат|пункт|документ/i.test(text);
  if (!demoMode && !explain && !citations && (address || subject || /срок|провер|месяц|свер|интервал|расхожден|правк/i.test(text))) {
    const item = run.journal.cases.find(row => row.case_id === f.case_id);
    if (!subject && item?.actions.length && !api.lastDecision(run, f.case_id)) {
      showGuided(run, { preferred: f.case_id });
    } else {
      agentSays(dialogFinding(run, f));
    }
    return;
  }
  let body = explain
    ? advice(f)
    : citations
      ? "<p>По этим ссылкам откроются пункты именно той редакции, которую проверил агент.</p>"
      : /срок|провер|месяц|сверк/i.test(text)
        ? findingCard(f, run.run_id)
        : "<p>Можно посмотреть результаты сверки, узнать основание правки или открыть исходный пункт документа.</p>";
  if (explain || citations) body += sourceButtons(run.run_id, f.evidence);
  if (subject || f !== primary(run)) {
    agentSays(`<div data-case="${e(f.case_id)}">${body}</div>`);
    return;
  }
  retire("preview", "frost", "publish");
  agentSays(body + nextActions(run, f));
}
function fileButtons(run: api.Snapshot, files: api.SourceFile[]) {
  const buttons = files.map(file =>
    `<button type="button" class="cite" data-run="${e(run.run_id)}" data-doc="${e(file.name)}"><span class="cite-label">${e(file.name)}</span></button>`
  );
  return '<div class="citations">' + buttons.join("") + "</div>";
}
function start(text: string) {
  if (session.opened) return;
  session.opened = true;
  save();
  history.replaceState(null, "", demoMode ? "?demo=1&chat=1" : "?chat=1");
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
    if (route.get("review") === "1") showGuided(run);
    else if (run.run_id === session.revised) revisionReport(run);
    else report(run);
    void refreshNotices();
  } else
    agentSays(
      "<p>Учебный комплект готов к сверке.</p>" + commands(action("analyze", "Проверить срок", true)),
    );
}
const actions: Record<string, () => void> = {
  upload: () => {
    setView("conversation");
    openUpload();
  },
  "attach-files": attachFiles,
  "upload-revision": () => { const run = currentRun(); if (run) openUpload(run); },
  results: () => {
    const run = currentRun();
    if (run) startGuided(run);
  },
  files: showFiles,
  attach: () => {
    select("#attach-label").textContent = "3 документа";
    dialog.close();
    (session.opened ? reply : entry).focus();
  },
  close: () => dialog.close(),
  restart: confirmRestart,
  reset: restart,
  analyze: analyzeCedar,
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
function pageReadingNote(result: { method?: string; issue?: string }) {
  const label = result.method === "ocr" ? "Текст распознан с изображения." : "";
  const note = [label, result.issue].filter(Boolean).join(" ");
  return note ? `<p>${e(note)}</p>` : "";
}

async function showCoveragePage(button: HTMLButtonElement, run: string, file: string, page: number) {
  const pane = button.nextElementSibling;
  if (!pane) return;
  button.disabled = true;
  pane.textContent = "Открываю страницу…";
  try {
    const result = await api.originalExcerpt(run, file, page, AbortSignal.timeout(60000));
    pane.innerHTML = `${pageReadingNote(result)}<blockquote>${e(result.text)}</blockquote>${result.truncated ? "<p>Показана часть страницы.</p>" : ""}
      <a href="/api${e(api.sourcePath(run, file))}" download>Скачать оригинал</a>`;
  } catch (error) {
    pane.textContent = error instanceof Error ? error.message : "Не удалось открыть страницу.";
  } finally {
    button.disabled = false;
  }
}
document.addEventListener("click", (event) => {
  const button = event.target instanceof Element ? event.target.closest("button") : null;
  if (!button) return;
  const d = button.dataset;
  if (d.emptyDetails) {
    const content = document.getElementById(d.emptyDetails);
    if (content) {
      content.hidden = !content.hidden;
      button.setAttribute("aria-expanded", String(!content.hidden));
    }
  } else if (d.openCase && d.run) {
    const run = runs.get(d.run);
    if (run) void openResults(run, d.openCase);
  } else if (d.coveragePage && d.file && d.sourceRun) void showCoveragePage(button, d.sourceRun, d.file, Number(d.coveragePage));
  else if (d.notice) openNotice(d.notice);
  else if (d.view) {
    const returningToList = d.view === "library" && select("#chat").dataset.view === "reader";
    setView(d.view);
    if (returningToList) select("#library-list").querySelector<HTMLElement>('[aria-current="true"]')?.focus();
    if (d.view === "conversation" && documentsOrigin?.isConnected) {
      documentsOrigin.focus({ preventScroll: true });
      documentsOrigin = null;
    }
  } else if ((d.action === "results" || d.action === "full-report") && d.run) {
    const run = runs.get(d.run);
    if (run && !controller) {
      if (d.action === "results") startGuided(run);
      else void openResults(run);
    }
  }
  else if (d.action === "files" && d.run) {
    const run = runs.get(d.run);
    if (run && !controller) {
      if (currentRun()?.run_id !== run.run_id) activateRun(run);
      setSnapshots(allRuns(), run);
      showFiles();
    }
  } else if (d.run && d.doc) {
    const run = runs.get(d.run);
    if (!run) return;
    if (run.run_id !== currentRun()?.run_id) {
      if (controller) return;
      activateRun(run);
      report(run);
    }
    const from = dialog.contains(button) ? closeDetail() : button;
    const caseId = button.closest<HTMLElement>("[data-case]")?.dataset.case;
    void openDocument(
      run,
      d.doc,
      d.section,
      from || button,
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
  leaveGuided();
  select("#library-pack").focus({ preventScroll: true });
  void perform("Открываю решения по пунктам…", async signal => {
    await refreshJournal(run, signal);
    signal.throwIfAborted();
    report(run);
  });
});
bindComposer(select<HTMLFormElement>("#entry-form"), entry, select<HTMLButtonElement>("#first-send"), start);
bindComposer(select<HTMLFormElement>("#reply-form"), reply, select<HTMLButtonElement>("#reply-send"), answer);
resetReader();
renderAlerts();
const reportOptions = select("#report-options");
const compactHeader = matchMedia("(max-width: 700px)");
const reportButton = select("#open-results");
function arrangeHeader() {
  if (reportOptions.matches(":popover-open")) {
    reportOptions.hidePopover();
  }
  const host = compactHeader.matches ? reportOptions : select("#report-actions");
  host.prepend(reportButton);
}
arrangeHeader();
compactHeader.addEventListener("change", arrangeHeader);
select("#mobile-notices").onclick = () => {
  reportOptions.hidePopover();
  select("#bell").click();
};
select("#mobile-tour").onclick = () => {
  reportOptions.hidePopover();
  select(".lumo-tour-launcher").click();
};
function openReportTab(tab: "findings" | "history" | "questions") {
  reportOptions.hidePopover();
  const run = currentRun();
  if (run && !controller) void openResults(run, undefined, tab);
}
select("#report-history").addEventListener("click", () => openReportTab("history"));
select("#chat-questions").addEventListener("click", () => openReportTab("questions"));
select("#open-results").addEventListener("click", () => openReportTab("findings"));
select("#chat-download").addEventListener("click", () => reportOptions.hidePopover());
bindResults(savedInChat, (run, ev, caseId) => {
  void openDocument(
    run,
    ev.source_file || ev.doc_id,
    ev.section_id,
    select<HTMLButtonElement>(compactHeader.matches ? "#report-more" : "#open-results"),
    ev.version,
    { caseId, evidence: ev },
  );
}, (run, finding, question) => {
  showRun(run);
  userSays(question);
  reply.focus();
  void perform("Готовлю ответ…", signal => replyInRun(run, question, signal, finding));
});
function canUseTutorialExample() {
  return !requestedRun && !currentRun();
}

bindTutorial({
  hasRun: () => Boolean(currentRun()),
  isBusy: () => Boolean(controller),
  canUseExample: canUseTutorialExample,
  openExample: () => {
    if (!canUseTutorialExample() || controller) return;
    if (!demoMode) {
      demoMode = true;
      history.replaceState(null, "", session.opened ? "?demo=1&chat=1" : "?demo=1");
    }
    const question = "Какой срок проверки у Кедра?";
    if (session.opened) answer(question);
    else start(question);
  },
  openUpload: () => openUpload(),
  canPreviewExampleRevision: () => demoMode && Boolean(revisionBase()) && !session.revised && !proposed,
  previewExampleRevision: previewRevision,
  openReport: tab => {
    const run = currentRun();
    if (run && !controller) void openResults(run, undefined, tab);
  },
});

if (requestedRun) {
  openChat(false);
  void perform("Открываю сохранённую сверку…", async (signal) => {
    if (!z.uuid().safeParse(requestedRun).success) throw Error("Ссылка на сверку некорректна.");
    const run = await remember(requestedRun, signal);
    signal.throwIfAborted();
    sharedRun = run;
    showRun(run);
    if (route.get("review") === "1") {
      showGuided(run);
    } else if (route.get("chat") === "1") {
      replyInRun(run, "");
    } else {
      report(run);
      void openResults(run);
    }
    void refreshNotices();
  });
} else if (!demoMode && route.get("chat") === "1") {
  openChat(false);
  openCurrentCorpus("");
} else if (demoMode && route.get("chat") === "1" && session.opened) {
  openChat(false);
  void perform("Открываю сохранённые результаты сверки…", restore);
} else {
  session = empty();
  if (route.get("preview") === "chat") start(demoMode ? "Какой срок проверки у «Кедра»?" : "Какие документы в корпусе?");
}
