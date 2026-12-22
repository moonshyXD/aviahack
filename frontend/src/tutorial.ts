import "./tutorial.css";
import wave from "../docs/mascots/tutorial/wave.webp";
import up from "../docs/mascots/tutorial/up.webp";
import left from "../docs/mascots/tutorial/left.webp";
import down from "../docs/mascots/tutorial/down.webp";
import ledger from "../docs/mascots/knit-ledger.png";
import { select, setView } from "./ui";

type Screen = "question" | "upload" | "source" | "report" | "history" | "revision";

interface Step {
  title: string;
  text: string;
  mobileText?: string;
  target?: string;
  screen?: Screen;
  example?: true;
}

const invitation: Step = {
  title: "Показать, как работает Lumo?",
  text: "Покажу, как загрузить документы, открыть цитату и проверить предложенные правки.",
};

const welcome: Step = {
  title: "Знакомство с Lumo",
  text: "Привет! Покажу, как задать вопрос о документах, проверить мой ответ и принять решение по правке.",
};
const question: Step = {
  title: "Задать вопрос",
  text: "Напиши, что хочешь узнать, и нажми «Отправить». Например: «Какой срок проверки у Кедра?»",
  mobileText: "Введи вопрос и коснись самолётика. Например: «Какой срок проверки у Кедра?»",
  target: "#entry, #reply",
  screen: "question",
};
const send: Step = {
  title: "Отправить вопрос",
  text: "Нажми на самолётик, когда вопрос готов. В ответе я покажу вывод и документы, на которые опираюсь.",
  target: "#first-send, #reply-send",
  screen: "question",
};
const attach: Step = {
  title: "Свой комплект",
  text: "Скрепка открывает загрузку своих документов. Можно приложить TXT, Markdown, PDF и DOCX.",
  mobileText: "Коснись скрепки, чтобы приложить свои документы.",
  target: "#home .attachment, #reply-form .file-btn",
  screen: "question",
};
const chooseFiles: Step = {
  title: "Выбрать файлы",
  text: "Укажи название комплекта и дату анализа, затем выбери файлы. От даты зависит, какие редакции участвуют в сверке.",
  mobileText: "Укажи название и дату анализа. Затем коснись «Выбрать файлы».",
  target: "#upload .upload-picker",
  screen: "upload",
};
const check: Step = {
  title: "Запустить сверку",
  text: "Когда файлы добавлены, нажми «Проверить набор». Можно сверить свои файлы между собой или сравнить их с корпусом.",
  mobileText: "Когда файлы добавлены, коснись «Проверить набор».",
  target: "#upload-submit",
  screen: "upload",
};
const example: Step = {
  title: "Учебный пример",
  text: "Открой комплект «Кедр». На нём покажу точную цитату, отчёт и решения по правкам.",
  screen: "question",
  example: true,
};

const citationSelector = "#thread [data-panel=sources], #thread .cite[data-doc^=P84], #thread .dialog-finding .cite, #thread .cite";
const source: Step = {
  title: "Открыть источник",
  text: "Нажми «Источники» под ответом. Я открою нужный пункт именно в той редакции, на которую сослался.",
  mobileText: "Коснись кнопки «Источники». Я открою нужный пункт документа.",
  screen: "question",
};
const quoteMobile: Step = {
  title: "Проверить точную цитату",
  text: "Здесь указан пункт и выделена точная цитата. К списку файлов можно вернуться кнопкой «К списку документов».",
  mobileText: "Здесь выделена цитата. Нажми «К списку документов», чтобы вернуться к файлам.",
  target: "#reader-content .is-cited mark, #reader-content .is-cited, #reader-content .reader-sheet h3",
  screen: "source",
};
const quoteDesktop: Step = {
  ...quoteMobile,
  text: "Справа открыт текст источника с выделенным пунктом. Кнопка «К списку документов» вернёт тебя к файлам.",
};
const report: Step = {
  title: "Полный отчёт",
  text: "Здесь открываются все результаты сверки, журнал решений и вопросы, переданные эксперту.",
  mobileText: "Открой меню «•••» вверху чата и выбери «Полный отчёт».",
  target: "#open-results, #report-more",
  screen: "question",
};
const filters: Step = {
  title: "Найти расхождение",
  text: "Отфильтруй пункты по типу расхождения и критичности. Открой «Подробности», чтобы проверить основание.",
  mobileText: "Выбери тип расхождения или критичность, чтобы сократить список.",
  target: "#results-filters",
  screen: "report",
};
const decision: Step = {
  title: "Решение по правке",
  text: "Палец вверх принимает правку, палец вниз отклоняет её. Карандаш открывает свою формулировку, а «Передать эксперту» сохраняет вопрос.",
  mobileText: "👍 принять · 👎 отклонить. Карандаш меняет текст. «Передать эксперту» сохраняет вопрос.",
  target: "#results .finding-actions.review-controls",
  screen: "report",
};
const journal: Step = {
  title: "Журнал решений",
  text: "Здесь видны принятые, отклонённые и изменённые правки. Раскрой «Что изменилось», чтобы сравнить формулировки.",
  mobileText: "Открой «Журнал решений». В записи можно раскрыть «Что изменилось».",
  target: '#results [data-review="history"]',
  screen: "history",
};
const download: Step = {
  title: "Скачать отчёт",
  text: "Выбери DOCX, HTML или JSON. Кнопка сохранит полный отчёт со всеми пунктами сверки.",
  mobileText: "Выбери DOCX, HTML или JSON и коснись «Скачать отчёт».",
  target: "#results .report-file-controls",
  screen: "history",
};
const revision: Step = {
  title: "Новая редакция",
  text: "Если документ обновился, открой «Новую редакцию» и посмотри, какие выводы изменятся. Применение новой редакции подтверждается отдельно.",
  target: '#results-revision, #thread [data-action="preview"], #thread [data-action="publish"]',
  screen: "revision",
};

const farewell: Step = {
  title: "Я рядом",
  text: "Если что, я буду тут и помогу. Нажми на меня в левом углу, чтобы снова открыть подсказки.",
  mobileText: "Если что, я буду тут и помогу. Чтобы снова открыть подсказки, коснись меня слева внизу.",
};

const tutorialSeenKey = "lumo-tutorial-seen";
const tutorialOfferedKey = "lumo-tutorial-offered";

interface TutorialSite {
  hasRun: () => boolean;
  canUseExample: () => boolean;
  isBusy: () => boolean;
  openExample: () => void;
  openUpload: () => void;
  openReport: (tab: "findings" | "history") => void;
  canPreviewExampleRevision: () => boolean;
  previewExampleRevision: () => void;
}

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), Math.max(min, max));

export function bindTutorial(site: TutorialSite) {
  const breakpoint = matchMedia("(max-width: 899px), (pointer: coarse) and (max-height: 500px)");
  const launcher = document.createElement("button");
  launcher.type = "button";
  launcher.className = "lumo-tour-launcher";
  launcher.setAttribute("aria-label", "Открыть туториал Lumo");
  launcher.setAttribute("aria-controls", "lumo-tour");
  launcher.setAttribute("aria-expanded", "false");
  launcher.title = "Туториал Lumo";
  launcher.innerHTML = '<img alt="" width="58" height="55">';
  const launcherImage = select<HTMLImageElement>("img", launcher);

  const overlay = document.createElement("div");
  overlay.id = "lumo-tour";
  overlay.setAttribute("popover", "manual");
  overlay.innerHTML = `
    <div class="lumo-tour-ring" aria-hidden="true" hidden></div>
    <section class="lumo-tour-card" aria-labelledby="lumo-tour-title">
      <div class="lumo-tour-header">
        <p class="lumo-tour-count"></p>
        <button type="button" class="lumo-tour-close" aria-label="Закрыть туториал" title="Пропустить">×</button>
      </div>
      <div class="lumo-tour-content">
        <img class="lumo-tour-pose" alt="" width="76" height="73">
        <div>
          <h2 id="lumo-tour-title" tabindex="-1"></h2>
          <p class="lumo-tour-text"></p>
        </div>
      </div>
      <div class="lumo-tour-actions">
        <button type="button" class="lumo-tour-back">Назад</button>
        <button type="button" class="lumo-tour-example" hidden>Открыть пример</button>
        <button type="button" class="lumo-tour-preview" hidden>Предпросмотр P84</button>
        <button type="button" class="lumo-tour-next">Далее</button>
      </div>
    </section>`;
  document.body.append(launcher, overlay);

  const card = select(".lumo-tour-card", overlay);
  const content = select(".lumo-tour-content", card);
  const title = select("#lumo-tour-title", card);
  const text = select(".lumo-tour-text", card);
  const count = select(".lumo-tour-count", card);
  const pose = select<HTMLImageElement>(".lumo-tour-pose", card);
  const ring = select(".lumo-tour-ring", overlay);
  const back = select<HTMLButtonElement>(".lumo-tour-back", card);
  const next = select<HTMLButtonElement>(".lumo-tour-next", card);
  const exampleButton = select<HTMLButtonElement>(".lumo-tour-example", card);
  const previewButton = select<HTMLButtonElement>(".lumo-tour-preview", card);
  const reportDialog = select<HTMLDialogElement>("#results");
  const uploadDialog = select<HTMLDialogElement>("#upload");
  const chat = select("#chat");
  let steps: Step[] = [];
  let index = 0;
  let tourOpen = false;
  let seen = false;
  let offered = false;
  try {
    seen = localStorage.getItem(tutorialSeenKey) === "1";
    offered = localStorage.getItem(tutorialOfferedKey) === "1";
  } catch {
    // Repeat launch still works when local storage is unavailable.
  }
  let workTrack = false;
  let tourUpload = false;
  let requestedExample = false;
  let focusedTarget: HTMLElement | undefined;
  let frame = 0;
  let focusCard = false;

  function modal() {
    return Array.from(document.querySelectorAll<HTMLDialogElement>("dialog:modal")).at(-1);
  }

  function syncLauncher(dialog: HTMLDialogElement | undefined) {
    const host = dialog === reportDialog ? dialog : document.body;
    if (launcher.parentElement !== host) host.append(launcher);
    const withBook = seen || offered || !chat.hidden;
    const image = withBook ? ledger : wave;
    if (launcherImage.getAttribute("src") !== image) launcherImage.src = image;
    launcher.classList.toggle("lumo-tour-launcher--ledger", withBook);
    const label = seen ? "Повторить туториал Lumo" : "Открыть туториал Lumo";
    launcher.setAttribute("aria-label", label);
    launcher.title = label;
    launcher.hidden = tourOpen || (!!dialog && dialog !== reportDialog);
  }

  function visible(selector: string, scope: ParentNode = document) {
    return Array.from(scope.querySelectorAll<HTMLElement>(selector)).find(element =>
      element.getClientRects().length > 0 && getComputedStyle(element).visibility === "visible"
    );
  }

  function citation(scope?: ParentNode) {
    // Prefer the cited exception in the sample and the main answer's citation in other runs.
    return visible("#thread .cite[data-doc^=P84]", scope) || visible(citationSelector, scope);
  }

  function showReport(tab: "findings" | "history") {
    const selected = reportDialog.querySelector(`[data-review="${tab}"][aria-pressed="true"]`);
    if (!reportDialog.open || !selected || reportDialog.classList.contains("single-case")) site.openReport(tab);
  }

  function prepare(step: Step) {
    if (step.screen === "upload") {
      if (!uploadDialog.open && !modal()) site.openUpload();
      tourUpload = uploadDialog.open;
      return;
    }
    if (tourUpload && uploadDialog.open) uploadDialog.close();
    if (step.screen === "history" || step.screen === "report") {
      showReport(step.screen === "history" ? "history" : "findings");
      return;
    }
    if (step.screen === "revision" && visible("#results-revision")) return;
    if (step.screen && reportDialog.open) reportDialog.close();
    if (step.screen === "source" && chat.dataset.view !== "reader") {
      setView("conversation");
      const link = citation();
      if (link) {
        link.click();
        if (link.dataset.panel === "sources") {
          visible(".source-queue footer button[data-doc]")?.click();
        }
      } else {
        setView("library");
        visible("#library-list .library-file")?.click();
      }
    } else if (step.screen === "question" || step.screen === "revision") setView("conversation");
  }

  function workSteps() {
    return breakpoint.matches
      ? [source, quoteMobile, report, filters, decision, journal, download, farewell]
      : [source, quoteDesktop, report, filters, decision, journal, download, revision, farewell];
  }

  function starterSteps() {
    return breakpoint.matches
      ? [welcome, question, attach, chooseFiles, check, example, farewell]
      : [welcome, question, send, attach, chooseFiles, check, example, farewell];
  }

  function renderStep(prepareScreen = true, moveFocus = true) {
    const step = steps[index];
    const phone = breakpoint.matches;
    const offering = step === invitation;
    count.hidden = offering;
    count.textContent = `${phone ? "" : "Компьютер · "}${index + 1} из ${steps.length}`;
    title.textContent = step.title;
    text.textContent = step === farewell && site.hasRun()
      ? "Подсказки можно открыть снова в меню отчёта. Выбери «Обучение Lumo»."
      : phone ? step.mobileText ?? step.text : step.text;
    card.classList.toggle("lumo-tour-card--phone", phone);
    card.classList.toggle("lumo-tour-card--farewell", step === farewell);
    back.hidden = !offering && index === 0;
    back.textContent = offering ? "Позже" : "Назад";
    next.textContent = offering ? "Начать" : index === steps.length - 1 ? "Готово" : "Далее";
    exampleButton.hidden = !step.example;
    content.scrollTop = 0;
    focusedTarget = undefined;
    focusCard = moveFocus;
    if (prepareScreen) prepare(step);
    schedule();
  }

  function offerTutorial() {
    offered = true;
    try {
      localStorage.setItem(tutorialOfferedKey, "1");
    } catch {
      // The launcher remains available for the current page.
    }
    steps = [invitation];
    index = 0;
    tourOpen = true;
    launcher.setAttribute("aria-expanded", "true");
    renderStep(false, false);
  }

  function start() {
    const alreadyInReport = reportDialog.open;
    const alreadyInReader = chat.dataset.view === "reader";
    workTrack = site.hasRun();
    steps = workTrack ? workSteps() : starterSteps();
    index = workTrack && alreadyInReport
      ? steps.indexOf(filters)
      : workTrack && alreadyInReader ? 1 : 0;
    tourOpen = true;
    if (!seen) {
      seen = true;
      try {
        localStorage.setItem(tutorialSeenKey, "1");
      } catch {
        // The current page retains the launch state.
      }
    }
    launcher.setAttribute("aria-expanded", "true");
    renderStep(!alreadyInReader);
  }

  function close() {
    tourOpen = false;
    requestedExample = false;
    tourUpload = false;
    launcher.setAttribute("aria-expanded", "false");
    if (overlay.matches(":popover-open")) overlay.hidePopover();
    const dialog = modal();
    syncLauncher(dialog);
    if (!launcher.hidden) launcher.focus({ preventScroll: true });
    else dialog?.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
    schedule();
  }

  function getTarget(step: Step, dialog: HTMLDialogElement | undefined) {
    const scope = dialog && dialog !== reportDialog ? dialog : document;
    if (step === source) return citation(scope) || visible(".pack-picker", scope);
    if (!step.target) return;
    if (step === decision) return visible(step.target, scope) || visible("#results .finding-details", scope);
    // The quote is narrower than its block, and should be preferred wherever present.
    if (step === quoteMobile || step === quoteDesktop)
      return visible("#reader-content .is-cited mark", scope) || visible(step.target, scope);
    return visible(step.target, scope);
  }

  function inView(element: HTMLElement, width: number, height: number) {
    const rect = element.getBoundingClientRect();
    if (rect.left >= width || rect.right <= 0 || rect.top >= height || rect.bottom <= 0) return;
    for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
      const style = getComputedStyle(parent);
      if (!/(auto|scroll|hidden|clip)/.test(style.overflowY)) continue;
      const bounds = parent.getBoundingClientRect();
      if (rect.top < bounds.top - 1 || rect.bottom > bounds.bottom + 1) return;
    }
    return rect;
  }

  function position(target: DOMRect | undefined, width: number, height: number) {
    const margin = 12;
    const distance = 16;
    const w = card.offsetWidth;
    const h = card.offsetHeight;
    const ending = steps[index] === farewell;
    let x = ending ? margin : width - w - margin;
    let y = height - h - margin;
    let image = ending ? ledger : wave;
    let flip = false;
    if (target) {
      const centerX = (target.left + target.right) / 2;
      const centerY = (target.top + target.bottom) / 2;
      const centerCardY = clamp(centerY - h / 2, margin, height - h - margin);
      x = clamp(centerX - w / 2, margin, width - w - margin);
      if (width - target.right >= w + distance + margin) {
        x = target.right + distance;
        y = centerCardY;
        image = left;
      } else if (target.left >= w + distance + margin) {
        x = target.left - w - distance;
        y = centerCardY;
        image = left;
        flip = true;
      } else if (height - target.bottom >= h + distance + margin ||
        (target.top < h + distance + margin && target.top < height - target.bottom)) {
        y = clamp(target.bottom + distance, margin, height - h - margin);
        image = up;
        flip = centerX < x + 80;
      } else {
        y = clamp(target.top - h - distance, margin, height - h - margin);
        image = down;
        flip = centerX < x + 80;
      }
    }
    placeCard(x, y, image, flip);
    drawRing(target, new DOMRect(3, 3, width - 6, height - 6));
  }

  function placeCard(x: number, y: number, image: string, flip = false) {
    card.style.left = `${x}px`;
    card.style.top = `${y}px`;
    if (pose.getAttribute("src") !== image) pose.src = image;
    pose.style.scale = flip ? "-1 1" : "1 1";
  }

  function drawRing(target: DOMRect | undefined, viewport: DOMRect) {
    ring.hidden = !target;
    if (!target) return;
    const rect = cropRect(new DOMRect(target.x - 4, target.y - 4, target.width + 8, target.height + 8), viewport);
    Object.assign(ring.style, {
      left: `${rect.x}px`,
      top: `${rect.y}px`,
      width: `${rect.width}px`,
      height: `${rect.height}px`,
    });
  }

  function phoneViewport() {
    const viewport = window.visualViewport;
    const style = getComputedStyle(overlay);
    const padding = (side: string) => 8 + (parseFloat(style.getPropertyValue(`--tour-safe-${side}`)) || 0);
    const left = padding("left");
    const top = padding("top");
    return new DOMRect(
      (viewport?.offsetLeft || 0) + left,
      (viewport?.offsetTop || 0) + top,
      Math.max(0, (viewport?.width || document.documentElement.clientWidth) - left - padding("right")),
      Math.max(0, (viewport?.height || window.innerHeight) - top - padding("bottom")),
    );
  }

  function cropRect(rect: DOMRect, bounds: DOMRect) {
    const x = Math.max(rect.left, bounds.left);
    const y = Math.max(rect.top, bounds.top);
    return new DOMRect(x, y, Math.max(0, Math.min(rect.right, bounds.right) - x), Math.max(0, Math.min(rect.bottom, bounds.bottom) - y));
  }

  function phoneTarget(element: HTMLElement | undefined, view: DOMRect) {
    if (!element) return;
    let rect = cropRect(element.getBoundingClientRect(), view);
    for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
      const { overflowX, overflowY } = getComputedStyle(parent);
      const clipsX = /auto|scroll|hidden|clip/.test(overflowX);
      const clipsY = /auto|scroll|hidden|clip/.test(overflowY);
      if (!clipsX && !clipsY) continue;
      const bounds = parent.getBoundingClientRect();
      rect = cropRect(rect, new DOMRect(
        clipsX ? bounds.x : view.x, clipsY ? bounds.y : view.y,
        clipsX ? bounds.width : view.width, clipsY ? bounds.height : view.height,
      ));
    }
    if (rect.height > 4 && rect.width > 4) return rect;
  }

  function positionPhone(element: HTMLElement | undefined, dialog: HTMLDialogElement | undefined) {
    const viewport = phoneViewport();
    const target = phoneTarget(element, viewport);
    const footer = dialog === reportDialog ? visible(".results-footer", dialog)
      : !dialog ? visible("#chat .chat-foot") : undefined;
    const footerTop = footer?.getBoundingClientRect().top ?? viewport.bottom;
    const bottom = footerTop > viewport.top + 116 ? Math.min(viewport.bottom, footerTop - 8) : viewport.bottom;
    const above = target ? target.top - viewport.top - 10 : 0;
    const below = bottom - (target ? target.bottom + 10 : viewport.top);

    card.style.setProperty("--tour-width", `${viewport.width}px`);
    const naturalHeight = card.offsetHeight + Math.max(0, content.scrollHeight - content.clientHeight);
    const atTop = Boolean(target && below < naturalHeight && above > below);
    const available = atTop ? above : below;
    card.style.setProperty("--tour-height", `${Math.min(viewport.height, Math.max(116, available))}px`);
    const x = viewport.left + (viewport.width - card.offsetWidth) / 2;
    const header = dialog === reportDialog ? visible(".results-tabs", dialog)
      : dialog ? visible(".dialog-top", dialog) : visible(".masthead");
    const headerBottom = Math.max(viewport.top, (header?.getBoundingClientRect().bottom ?? viewport.top) + 8);
    const y = atTop
      ? (target && headerBottom + card.offsetHeight <= target.top - 10 ? headerBottom : viewport.top)
      : Math.max(viewport.top, bottom - card.offsetHeight);
    const step = steps[index];
    const spotlight = step === invitation ? undefined : target;
    const image = spotlight ? (atTop ? down : up) : step === farewell ? ledger : wave;
    placeCard(x, y, image, Boolean(spotlight && spotlight.left + spotlight.width / 2 < x + 58));
    drawRing(spotlight, viewport);
  }

  function update() {
    frame = 0;
    syncLauncher(modal());
    if (!tourOpen) return;

    const hasRun = site.hasRun();
    if (steps[index] !== invitation && workTrack !== hasRun) {
      workTrack = hasRun;
      requestedExample = false;
      steps = workTrack ? workSteps() : starterSteps();
      index = 0;
      renderStep();
    }

    const host = modal() || document.body;
    if (overlay.parentElement !== host) {
      const restoreCoachFocus = overlay.contains(document.activeElement);
      if (overlay.matches(":popover-open")) overlay.hidePopover();
      host.append(overlay);
      focusCard ||= restoreCoachFocus;
    }
    if (!overlay.matches(":popover-open")) overlay.showPopover();

    exampleButton.disabled = !site.canUseExample() || site.isBusy();
    if (steps[index].example) {
      const waiting = requestedExample && site.isBusy();
      exampleButton.textContent = waiting ? "Открываю…" : "Открыть пример";
      if (requestedExample && !waiting && !site.hasRun()) {
        text.textContent = "Учебный комплект пока не открылся. Можно повторить запуск или продолжить в чате.";
      }
    }

    const step = steps[index];
    const dialog = modal();
    const target = getTarget(step, dialog);
    previewButton.hidden = step !== revision || Boolean(target) || !site.canPreviewExampleRevision();
    previewButton.disabled = site.isBusy();
    if (target && target !== focusedTarget) {
      target.scrollIntoView({ block: step === decision ? "center" : "nearest", inline: "nearest" });
    }
    focusedTarget = target;
    if (breakpoint.matches) {
      const anchor = step === invitation && !dialog ? visible("#entry-form, #reply-form") : target;
      positionPhone(anchor, dialog);
    } else {
      const width = document.documentElement.clientWidth;
      const height = window.visualViewport?.height || window.innerHeight;
      card.style.setProperty("--tour-width", `${width - 24}px`);
      card.style.setProperty("--tour-height", `${height - 24}px`);
      position(target && inView(target, width, height), width, height);
    }
    if (focusCard) {
      focusCard = false;
      title.focus({ preventScroll: true });
    }
  }

  function schedule() {
    if (!frame) frame = requestAnimationFrame(update);
  }

  launcher.addEventListener("click", start);
  select(".lumo-tour-close", card).addEventListener("click", close);
  back.addEventListener("click", () => {
    if (steps[index] === invitation) close();
    else { index--; renderStep(); }
  });
  next.addEventListener("click", () => {
    if (steps[index] === invitation) start();
    else if (index + 1 === steps.length) close();
    else { index++; renderStep(); }
  });
  exampleButton.addEventListener("click", () => {
    if (!site.canUseExample() || site.isBusy()) return;
    requestedExample = true;
    site.openExample();
    schedule();
  });
  previewButton.addEventListener("click", site.previewExampleRevision);
  document.addEventListener("keydown", event => {
    if (tourOpen && event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
  }, true);
  document.addEventListener("scroll", event => {
    if (tourOpen && event.target instanceof Node && !overlay.contains(event.target)) schedule();
  }, true);
  window.addEventListener("resize", schedule);
  window.visualViewport?.addEventListener("resize", schedule);
  window.visualViewport?.addEventListener("scroll", schedule);
  breakpoint.addEventListener("change", () => {
    if (!tourOpen) return;
    const current = steps[index];
    if (current !== invitation) {
      steps = workTrack ? workSteps() : starterSteps();
      index = steps.indexOf(current);
      if (index < 0) index = current.screen === "source" ? 1 : steps.indexOf(workTrack ? report : question);
    }
    renderStep(false, false);
  });
  new MutationObserver(mutations => {
    if (mutations.some(({ target }) => !overlay.contains(target) && !launcher.contains(target))) schedule();
  }).observe(document.body, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ["open", "hidden", "data-view", "data-loading", "disabled", "aria-pressed", "class"],
  });
  if (!seen && !offered) offerTutorial();
  else schedule();
}
