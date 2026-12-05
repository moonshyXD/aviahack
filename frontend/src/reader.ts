import { sourcePath, sourceText, type Evidence, type SourceFile, type Snapshot } from "./agent";
import { docTitle, explainFinding } from "./presentation";
import { highlightedQuote } from "./highlight";
import { action, escapeHtml as e, icon, reply, select, setView, termHelp } from "./ui";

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
  select("#file-gallery").hidden = true;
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
function documentHeading(f: SourceFile) {
  return f.collection ? (f.collection === "corpus" && f.doc_id ? docTitle(f.doc_id) : f.original_name || f.name) : fileLabel(f);
}
function publicationRef(f: SourceFile) {
  if (!f.source_url || f.provenance_kind !== "corpus") return;
  const match = /^https:\/\/ad\.easa\.europa\.eu\/blob\/[^/]+\/AD_(\d{4}-\d{4})(?:_\d+)?$/i.exec(f.source_url);
  return match?.[1];
}
const receivedDate = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Moscow",
});
function receivedTime(value: string) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return e(value);
  return `<time datetime="${e(value)}">${e(receivedDate.format(date))} МСК</time>`;
}
function pdfDetails(file: SourceFile) {
  const url = file.source_url;
  const source = url && /^https?:\/\//i.test(url)
    ? `<a href="${e(url)}" target="_blank" rel="noopener noreferrer">${e(url)}</a>` : e(url || "");
  const originHelp = file.provenance_kind === "corpus"
    ? "Содержимое PDF совпало с сохранённым оригиналом. Сведения об источнике взяты из корпуса."
    : "Сведения об источнике указали при загрузке файла.";
  const origin = file.provenance_kind === "corpus" ? "Оригинал из корпуса"
    : file.provenance_kind === "user" ? "Указал пользователь" : "";
  return `<details class="fold-control file-details"><summary>Сведения о файле</summary><dl class="pdf-origin">
    <dt>Имя файла</dt><dd class="paper-meta">${e(file.original_name || file.name)}</dd>
    ${origin ? "<dt>" + termHelp("Происхождение", "", originHelp) + "</dt><dd>" + origin + "</dd>" : ""}
    ${source ? "<dt>Адрес источника</dt><dd>" + source + "</dd>" : ""}
    ${file.observed_at ? "<dt>Время получения</dt><dd>" + receivedTime(file.observed_at) + "</dd>" : ""}</dl></details>`;
}
function renderCover(run: Snapshot) {
  const index = run.files.findIndex(file => file.name === selected);
  select("#file-gallery").hidden = index < 0;
  if (index < 0) return;
  const file = run.files[index];
  const name = file.original_name || file.name;
  select("#cover-format").textContent = name.includes(".") ? name.split(".").pop()!.toUpperCase() : "";
  select("#cover-title").textContent = documentHeading(file);
  select("#cover-filename").textContent = name === documentHeading(file) ? "" : name;
  select("#file-position").textContent = (index + 1) + " из " + run.files.length;
  select<HTMLButtonElement>("#file-prev").disabled = index === 0;
  select<HTMLButtonElement>("#file-next").disabled = index === run.files.length - 1;
}
function stepDocument(offset: number) {
  if (!current) return;
  const next = current.files[current.files.findIndex(file => file.name === selected) + offset];
  if (next) void openDocument(current, next.name);
}
select("#file-prev").onclick = () => stepDocument(-1);
select("#file-next").onclick = () => stepDocument(1);
select("#cover-open").onclick = () => {
  if (current) void openDocument(current, selected, undefined, select<HTMLButtonElement>("#cover-open"));
};
function library(run: Snapshot) {
  renderCover(run);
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
      <span class="doc-icon ${tint}"><span class="icon">${icon("sheet")}</span></span><span><strong>${e(documentHeading(f))}</strong><small>${e([f.collection === "upload" ? "Из загрузки" : f.collection === "corpus" ? "Из корпуса" : "", f.version && (publicationRef(f) ? "В силу с " : "Редакция ") + f.version].filter(Boolean).join(" · "))}</small></span></button>`;
    })
    .join("");
}
export function setSnapshots(runs: Snapshot[], display: Snapshot) {
  choices = runs;
  const initial = display.files.find((f) => f.doc_id?.startsWith("D")) || display.files[0];
  if (initial) void openDocument(display, initial.name);
  else { resetReader(); choices = runs; library(display); }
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
    const pdf = /\.pdf$/i.test(f.original_name || f.name);
    const ref = pdf && publicationRef(f);
    const heading = documentHeading(f);
    const subtitle = f.title && f.title !== heading ? `<p class="document-subject">${e(f.title)}</p>` : "";
    const date = f.version ? (ref ? "В силу с " : "Редакция ") + f.version : "";
    const meta = [f.collection === "upload" ? "Загруженный файл" : "", date].filter(Boolean).join(" · ");
    const download = `<a class="source-download" href="/api${sourcePath(run.run_id, f.name)}" download>Скачать ${pdf ? "PDF" : "оригинал"}</a>`;
    pane.innerHTML = `<article class="reader-sheet"><h3 tabindex="-1">${e(heading)}</h3>${subtitle}
      ${meta ? '<p class="document-meta">' + e(meta) + '</p>' : ''}
      ${related ? '<p class="paper-explanation">' + e(explainFinding(related)) + "</p>" : ""}
      ${blocks || (raw?.trim() ? "<blockquote>" + e(raw) + "</blockquote>" : "")}
      <div class="reader-actions">${download}${ref ? `<a href="https://ad.easa.europa.eu/ad/${ref}" target="_blank" rel="noopener noreferrer">Карточка EASA ↗</a>` : ""}</div>
      ${pdf ? pdfDetails(f) : ""}</article>`;
    if (from) {
      const target = pane.querySelector<HTMLElement>(".is-cited") || select<HTMLElement>("h3", pane);
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "nearest" });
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
  const fromLibrary = origin?.matches(".library-file, #cover-open");
  setView(fromLibrary ? "library" : "conversation");
  const back = fromLibrary
    ? document.querySelector<HTMLElement>('.library-file[aria-current="true"]')
    : origin;
  (back?.isConnected ? back : reply).focus({ preventScroll: true });
}
