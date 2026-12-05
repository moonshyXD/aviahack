import { sourcePath, sourceText, type Evidence, type SourceFile, type Snapshot } from "./agent";
import { docTitle, explainFinding } from "./presentation";
import { highlightedQuote } from "./highlight";
import { action, escapeHtml as e, icon, reply, select, setView } from "./ui";

const originals = new Map<string, string>();
let current: Snapshot | undefined;
let choices: Snapshot[] = [];
let selected = "";
let origin: HTMLElement | null = null;
let readRequest: AbortController | null = null;
let activeSection: string | undefined;
let selectedCitation: { caseId: string; evidence?: Evidence } | undefined;

export function resetReader() {
  readRequest?.abort();
  readRequest = null;
  originals.clear();
  choices = [];
  current = undefined;
  selected = "";
  origin = null;
  select("#library-list").replaceChildren();
  select("#file-count").textContent = "0";
  select("#pack-line").textContent = "Документы для сверки";
  select("#reader-content").textContent = "Здесь появится текст выбранного документа.";
}
export function runLabel(run: Snapshot) {
  const title = run.set_name || "Сверка документов";
  const appendix = title === "Кедр" && run.files.find((f) => f.doc_id === "P84");
  return title + (appendix ? " · P84, ред. " + appendix.version : "");
}
function fileLabel(f: SourceFile) {
  if (f.collection) return (f.collection === "upload" ? "Загрузка · " : "Корпус · ") + (f.original_name || f.name);
  return f.doc_id ? docTitle(f.doc_id) : f.name;
}
function pdfOrigin(file: SourceFile) {
  if (!/\.pdf$/i.test(file.name)) {
    return "";
  }
  const url = file.source_url;
  const source = url && /^https?:\/\//i.test(url)
    ? `<a href="${e(url)}" target="_blank" rel="noopener noreferrer">${e(url)}</a>`
    : e(url || "не указан");
  const origin = file.provenance_kind === "corpus" ? "Совпадение с оригиналом из корпуса"
    : file.provenance_kind === "user" ? "Данные указал пользователь" : "";
  return `<dl class="pdf-origin">${origin ? "<dt>Происхождение</dt><dd>" + origin + "</dd>" : ""}
    ${file.title ? "<dt>Название источника</dt><dd>" + e(file.title) + "</dd>" : ""}
    <dt>URL источника</dt><dd>${source}</dd>
    <dt>Время получения</dt><dd>${e(file.observed_at || "не указано")}</dd></dl>`;
}
function library(run: Snapshot) {
  select("#file-count").textContent = String(run.files.length);
  select("#pack-line").innerHTML =
    choices.length > 1
      ? '<select id="library-pack" aria-label="Комплект и редакция">' +
        choices
          .map(
            (s) =>
              `<option value="${e(s.run_id)}"${s.run_id === run.run_id ? " selected" : ""}>${e(runLabel(s))}</option>`,
          )
          .join("") +
        "</select>"
      : e("Комплект «" + runLabel(run).split(" · ")[0] + "»");
  select("#library-list").innerHTML = run.files
    .map((f) => {
      const tint = f.doc_id?.startsWith("P") ? "green" : f.doc_id?.startsWith("D") ? "pink" : "blue";
      return `<button class="library-file" data-run="${e(run.run_id)}" data-doc="${e(f.name)}" aria-current="${f.name === selected}">
      <span class="doc-icon ${tint}"><span class="icon">${icon("file")}</span></span><span><strong>${e(fileLabel(f))}</strong><small>Редакция ${e(f.version || "не указана")}</small></span></button>`;
    })
    .join("");
}
export function setSnapshots(runs: Snapshot[], display: Snapshot) {
  choices = runs;
  const initial = display.files.find((f) => f.doc_id?.startsWith("D")) || display.files[0];
  if (initial) void openDocument(display, initial.name);
}
function paragraphs(text: string) {
  const lines = text.split(/\r?\n/);
  const items: { id: string; text: string }[] = [];
  for (const line of lines) {
    const m = line.match(/^\s*(\d+(?:\.\d+)*)[.)]\s+(.+)$/);
    if (m) items.push({ id: m[1], text: m[2] });
    else if (items.length && line.trim()) items[items.length - 1].text += "\n" + line;
  }
  return items;
}
export async function openDocument(
  run: Snapshot,
  name: string,
  section?: string,
  from?: HTMLElement,
  version?: string,
  citation?: { caseId: string; evidence?: Evidence },
) {
  if (from) {
    origin = from;
    setView("reader");
  }
  readRequest?.abort();
  const f = run.files.find(
    (item) => (item.name === name || item.doc_id === name) && (!version || item.version === version),
  );
  if (!f) {
    select("#reader-content").textContent = "В этой сверке нет исходного файла указанной редакции.";
    return;
  }
  const controller = (readRequest = new AbortController());
  current = run;
  selected = f.name;
  activeSection = section;
  selectedCitation = citation;
  library(run);
  const pane = select("#reader-content");
  const key = run.run_id + "/" + f.name;
  pane.textContent = "Открываю исходный документ…";
  try {
    let raw = originals.get(key);
    if (raw === undefined && /\.txt$/i.test(f.name)) {
      raw = await sourceText(run.run_id, f.name, controller.signal);
      if (controller.signal.aborted) return;
      originals.set(key, raw);
    }
    const parts = paragraphs(raw || "");
    const cited = run.report.findings
      .flatMap((x) => x.evidence)
      .filter(
        (ev) =>
          (ev.source_file === f.name || (!ev.source_file && ev.doc_id === f.doc_id)) &&
          ev.version === f.version,
      );
    const clicked = citation?.evidence;
    for (const ev of clicked && cited.includes(clicked) ? [clicked, ...cited] : cited)
      if (!parts.some((p) => p.id === ev.section_id)) parts.push({ id: ev.section_id, text: ev.quote });
    const point = section || parts[0]?.id;
    const matches = run.report.findings.filter((row) => !citation || row.case_id === citation.caseId);
    const forPoint = (id: string) => {
      for (const finding of matches) {
        const evidence =
          clicked?.section_id === id && finding.evidence.includes(clicked) && cited.includes(clicked)
            ? clicked
            : finding.evidence.find((ev) => ev.section_id === id && cited.includes(ev));
        if (evidence) return { finding, evidence };
      }
    };
    const blocks = parts
      .map((p) => {
        const isCited = p.id === point;
        const match = isCited && forPoint(p.id);
        const marked = match ? highlightedQuote(p.text, match.evidence, match.finding) : e(p.text);
        const interval = p.text.match(/\d+(?:[.,]\d+)?\s+месяц(?:а|ев)?/i)?.[0];
        return `<section class="reading-point${isCited ? " is-cited" : ""}" tabindex="-1" data-point="${e(p.id)}"><span class="point-code">Пункт ${e(p.id)}</span>
        ${interval ? "<p>В документе — <mark>" + e(interval) + "</mark></p>" : ""}
        <details class="point-quote"${isCited || !interval ? " open" : ""}><summary>Точная цитата<span class="sr-only"> из пункта ${e(p.id)}</span></summary><blockquote>${marked}</blockquote></details></section>`;
      })
      .join("");
    const related = point && forPoint(point)?.finding;
    pane.innerHTML = `<article class="reader-sheet"><div class="paper-meta">${e(f.name)} · Редакция ${e(f.version || "не указана")}</div>
      <h3>${e(fileLabel(f))}</h3>${pdfOrigin(f)}${related ? '<p class="paper-explanation">' + e(explainFinding(related)) + "</p>" : ""}
      ${blocks || "<blockquote>" + e(raw || "Откройте оригинал для просмотра.") + "</blockquote>"}
      <a class="source-download" href="/api${sourcePath(run.run_id, f.name)}" download>Скачать оригинал</a></article>`;
    if (from) {
      const row = pane.querySelector<HTMLElement>(".is-cited");
      row?.focus({ preventScroll: true });
      row?.scrollIntoView({ block: "nearest" });
    }
  } catch (error) {
    if (controller.signal.aborted) return;
    pane.innerHTML =
      "<p>" +
      e(error instanceof Error ? error.message : "Не удалось открыть документ") +
      "</p>" +
      action("retry-source", "Открыть ещё раз");
  }
}
export function retrySource() {
  if (current) void openDocument(current, selected, activeSection, undefined, undefined, selectedCitation);
}
export function backToConversation() {
  const fromLibrary = origin?.classList.contains("library-file");
  setView(fromLibrary ? "library" : "conversation");
  const back = fromLibrary
    ? document.querySelector<HTMLElement>('.library-file[aria-current="true"]')
    : origin;
  (back?.isConnected ? back : reply).focus({ preventScroll: true });
}
