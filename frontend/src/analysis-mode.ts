import { select } from "./ui";

type Mode = "template" | "deepseek";
const storageKey = "lumo-analysis-mode";
let selected: Mode | null = null;

export function analysisMode(): Mode {
  if (!selected) throw new Error("Сначала выберите режим сверки.");
  return selected;
}

function savedMode(): Mode | null {
  try {
    const saved = sessionStorage.getItem(storageKey);
    if (saved === "lumo") {
      return "template";
    }
    return saved === "template" || saved === "deepseek" ? saved : null;
  } catch {
    return null;
  }
}

export function chooseAnalysisMode(start: () => void) {
  const panel = select<HTMLDialogElement>("#analysis-mode");
  const triggers = [select<HTMLButtonElement>("#change-mode"), select<HTMLButtonElement>("#home-change-mode")];
  const local = select<HTMLButtonElement>("#choose-template");
  const remote = select<HTMLButtonElement>("#choose-deepseek");
  const status = select("#mode-status");
  let generation = 0;

  function choose(mode: Mode) {
    const first = selected === null;
    generation++;
    selected = mode;
    document.documentElement.dataset.analysisChoice = mode;
    try {
      sessionStorage.setItem(storageKey, mode);
    } catch { /* The choice still applies while the page is open. */ }
    const label = mode === "template" ? "По шаблону" : "DeepSeek";
    for (const trigger of triggers) {
      trigger.textContent = label;
      trigger.setAttribute("aria-label", "Сменить режим сверки. Сейчас " + label);
      trigger.hidden = false;
    }
    if (panel.open) panel.close();
    if (first) start();
  }

  async function open(restore = false) {
    const ticket = ++generation;
    remote.disabled = true;
    status.textContent = "Проверяем, настроен ли ключ…";
    panel.showModal();
    try {
      const response = await fetch("/api/analysis-modes", { cache: "no-store", signal: AbortSignal.timeout(6000) });
      if (!response.ok) throw new Error();
      const available = (await response.json()).deepseek === true;
      if (ticket !== generation) return;
      remote.disabled = !available;
      status.textContent = available ? "Ключ стенда подключён." : "На стенде ещё не настроен ключ.";
      if (restore && available) choose("deepseek");
    } catch {
      if (ticket === generation) status.textContent = "Не удалось проверить ключ. Можно выбрать разбор по шаблону.";
    }
  }

  local.onclick = () => choose("template");
  remote.onclick = () => choose("deepseek");
  for (const trigger of triggers) trigger.onclick = () => void open();
  panel.addEventListener("cancel", event => {
    if (!selected) event.preventDefault();
  });
  const saved = savedMode();
  if (saved === "template") choose(saved);
  else void open(saved === "deepseek");
}
