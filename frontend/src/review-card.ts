import type { DecisionAction, EditorialCase, Finding, Snapshot } from "./agent";
import { reviewWording } from "./editorial";
import { highlightedProposal, singleValue } from "./highlight";
import { advice, docTitle, expertScoreHelp, explainFinding, months, target, verdictText } from "./presentation";
import { escapeHtml as e, icon } from "./ui";
import reviewer from "../docs/mascots/lumo-review.png";
import expert from "../docs/mascots/lumo-phone.png";
import done from "../docs/mascots/lumo-present.png";

const labels = { accepted: "Принять", rejected: "Отклонить", referred: "Передать эксперту" };
const symbols = { accepted: "thumb", rejected: "thumb", referred: "expert" };

export function canChoose(item: EditorialCase, finding: Finding, choice: DecisionAction) {
  if (!item.actions.includes(choice)) {
    return false;
  }
  if (finding.verdict === "needs_expert" || finding.expert_review?.required) {
    return choice === "referred";
  }
  return true;
}

function choiceButton(choice: keyof typeof labels) {
  return `<button type="button" class="vote" data-choice="${choice}">${icon(symbols[choice])}${labels[choice]}</button>`;
}

function summary(finding: Finding, item: EditorialCase) {
  const quote = target(finding)?.quote || item.original_text;
  const variant = /Исполнение\s+([^.!?\n]+)/iu.exec(quote)?.[1];
  const subject = /Объект\s+([^.!?\n]+)/iu.exec(quote)?.[1];
  const basis = finding.evidence.find(ev => ev.role === "exception");
  const old = singleValue(quote, finding.type);
  const updated = singleValue(item.proposal, finding.type);
  const required = finding.expert_review?.required || finding.verdict === "needs_expert";
  let heading = required ? "Нужен эксперт" : verdictText(finding);
  let reason = explainFinding(finding);
  let change = "";
  if (old && updated && old !== updated && !required) {
    heading = subject || "Предложенная правка";
    if (finding.recommended_months != null) {
      heading = variant ? "Срок проверки для исполнения " + variant : "Срок проверки";
      const before = Number(old.split(/\s/)[0].replace(",", "."));
      const diff = before - finding.recommended_months;
      if (basis && Number.isInteger(diff) && diff !== 0 && basis.doc_id.startsWith("P")) {
        const delta = Math.abs(diff) === 6 ? "полгода" : months(Math.abs(diff));
        reason = "По пункту " + basis.section_id + " приложения " + basis.doc_id + " срок проверки на " +
          delta + (diff > 0 ? " короче" : " дольше") + ", чем в инструкции " + item.doc_id + ".";
      }
    }
    change = `<div class="revision-diff"><del>${e(old)}</del>${icon("arrow")}<ins>${e(updated)}</ins></div>`;
  }
  const short = change && (old?.length || 0) + (updated?.length || 0) <= 23;
  return `<div class="revision-content${short ? " compact-diff" : ""}">
      <img class="reviewer" src="${required ? expert : reviewer}" alt="">
      <h2 tabindex="-1">${e(heading)}</h2>${change}
      <p>${e(reason)}</p>
    </div>`;
}

export function reviewCard(run: Snapshot, item: EditorialCase, finding: Finding, extras: string, report: string) {
  const can = (choice: DecisionAction) => canChoose(item, finding, choice);
  const wording = reviewWording(run, item);
  const proposal = wording.text && finding.verdict === "conflict"
    ? `<div class="guided-proposal"><strong>${wording.label}</strong><blockquote>${highlightedProposal(wording.text, finding.type)}</blockquote></div>` : "";
  const editor = can("modified")
    ? `<button type="button" data-choice="modified" aria-label="Редактировать правку" title="Редактировать правку">${icon("pencil")}</button>` : "";
  const votes = (["accepted", "rejected", "referred"] as const).filter(can).map(choiceButton).join("");
  const heading = item.doc_id ? docTitle(item.doc_id) : item.source_file || item.case_id;
  const point = item.section_id ? " · Пункт " + item.section_id : "";
  const index = run.report.findings.indexOf(finding);
  const ready = can("accepted") || can("rejected");
  return `<section class="guided-case" data-case="${e(item.case_id)}" data-run="${e(run.run_id)}">
    <div class="swipe-mark" aria-hidden="true">${icon("thumb")}</div>
    <div class="review-paper" ${ready ? "data-swipable" : ""}>
      <div class="paper-tab"><button type="button" data-open-case="${e(item.case_id)}" data-run="${e(run.run_id)}"
        aria-label="Рассмотреть ${finding.verdict === "conflict" ? "правку" : "пункт"}" title="${e(heading + point)}">
        ${icon("file")}<strong><span>${e(heading)}</span><span>${e(item.doc_id || heading)}</span></strong>${e(point)}</button>${editor}</div>
      ${summary(finding, item)}
    </div>
    <div class="guided-controls">
      <div class="guided-options">${votes}
        <div class="swipe-cue" role="status"><span></span>${icon("arrow")}</div>
        <button type="button" data-panel="sources" aria-haspopup="dialog">${icon("book")}Источники</button>
      </div>
      <form class="guided-wording" hidden><label>Ваша формулировка<textarea required maxlength="16000" rows="3"></textarea></label>
        <button class="action" type="submit">Сохранить</button><button type="button" class="action" data-cancel>Отмена</button>
      </form>
      <p class="guided-status" role="status"></p>
    </div>
    <div class="guided-score">${expertScoreHelp(finding, "Участие эксперта", true)}</div>
    <details class="review-details"><summary>Подробности сверки</summary>
      ${proposal}${advice(finding)}${extras}
      <p>Пункт ${index + 1} из ${run.report.findings.length}</p>
    </details>
    <div class="guided-resources">${report}</div>
  </section>`;
}

export function completion(title: string, text: string, actions: string) {
  return `<section class="review-finish">
    <div class="review-paper"><div class="paper-tab">${icon("check")}Сверка</div>
      <div class="revision-content"><img class="reviewer" alt="" src="${done}">
        <h2 tabindex="-1">${e(title)}</h2><p>${e(text)}</p>
      </div>
    </div><div class="finish-actions">${actions}</div></section>`;
}
