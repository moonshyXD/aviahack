import { sourcePath, type Finding, type Snapshot } from "./agent";
import { findingTerms } from "./finding-terms";
import { highlightedQuote } from "./highlight";
import { citationLocation, docTitle, explainFinding, findingAddress } from "./presentation";
import { closeDetail, escapeHtml as e, icon, openDialog, select } from "./ui";
import ledger from "../docs/mascots/knit-ledger.png";

export function openGuidedSources(run: Snapshot, finding: Finding) {
  const sources = finding.evidence;
  const details = findingTerms(finding, false);
  if (!sources.length) {
    openDialog(findingAddress(finding), "Источники", "<p>К этому пункту не приложены цитаты.</p>" + details, "side");
    return;
  }
  const tabs = sources.map((ev, i) =>
    `<button type="button" aria-pressed="false" data-index="${i}">${e(ev.doc_id)} · ${e(citationLocation(ev).replace("Пункт ", "п. "))}</button>`
  ).join("");
  openDialog("", "Источники", `<section class="source-queue" data-case="${e(finding.case_id)}">
    <div class="source-switch" role="group" aria-label="Цитаты" ${sources.length === 1 ? "hidden" : ""}>${tabs}</div>
    <div class="source-body" aria-live="polite">
      <h3 data-source-title></h3><p class="source-address"></p><blockquote></blockquote>
      <div class="source-note"><img src="${ledger}" alt=""><h4>Основание вывода</h4>
        <p>${e(explainFinding(finding))}</p></div>
      <details class="fold-control"><summary>Подробности сверки</summary>${details}</details>
    </div>
    <footer><button type="button" data-run="${e(run.run_id)}">${icon("file")}Открыть документ</button>
      <a download>${icon("download")}Скачать оригинал</a>
      <button type="button" data-return>К ответу</button></footer></section>`, "side");
  const queue = select(".source-queue");
  const buttons = Array.from(queue.querySelectorAll<HTMLButtonElement>("[data-index]"));
  const open = select<HTMLButtonElement>("footer button", queue);
  const download = select<HTMLAnchorElement>("footer a", queue);
  select("[data-return]", queue).onclick = closeDetail;

  function show(index: number) {
    const source = sources[index];
    const file = run.files.find(file => source.source_file ? file.name === source.source_file :
      file.doc_id === source.doc_id && file.version === source.version);
    select("[data-source-title]", queue).textContent = docTitle(source.doc_id);
    select(".source-address", queue).textContent =
      [source.version && "Редакция " + source.version, citationLocation(source)].filter(Boolean).join(" · ");
    select("blockquote", queue).innerHTML = highlightedQuote(source.quote, source, finding);
    Object.assign(open.dataset, { doc: file?.name || source.doc_id, section: source.section_id, version: source.version });
    download.hidden = !file;
    if (file) {
      download.href = "/api" + sourcePath(run.run_id, file.name);
    }
    buttons.forEach((button, i) => button.setAttribute("aria-pressed", String(i === index)));
    buttons[index].scrollIntoView({ block: "nearest", inline: "nearest" });
    select(".source-body", queue).scrollTop = 0;
  }
  buttons.forEach((button, i) => {
    button.onclick = () => show(i);
    button.onkeydown = event => {
      if (!["ArrowLeft", "ArrowRight"].includes(event.key)) {
        return;
      }
      event.preventDefault();
      const next = (i + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
      buttons[next].focus();
      show(next);
    };
  });
  const special = sources.findIndex(ev => ev.role === "exception");
  show(Math.max(0, special));
}
