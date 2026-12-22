import { diffArrays } from "diff";
import type { Evidence, Finding } from "./agent";
import { escapeHtml } from "./ui";

const months = /(?<![\p{L}\p{N}.,])\d+(?:[.,]\d+)?\s+(?:месяц(?:а|ев)?|months?)(?![\p{L}\p{N}])/giu;
const quantity =
  /(?<![\p{L}\p{N}.,])(?:[≤≥<>]=?\s*|не (?:более|менее)\s+)?\d+(?:[.,]\d+)?[ \t\u00a0]*(?:мг|г|кг|мм|см|м|мл|л|мс|мин|ч|%|mg|g|kg|mm|cm|m|ml|l|ms|min|h)(?![\p{L}\p{N}])/giu;
const valuePatterns: Record<string, RegExp> = { dates: months, numeric: quantity, units: quantity };

export function singleValue(text: string, type: string) {
  const pattern = valuePatterns[type];
  const matches = pattern ? Array.from(text.matchAll(pattern)) : [];
  return matches.length === 1 ? matches[0][0] : undefined;
}

function mark(text: string, snippet: string, offset: number, tone: string, compact: boolean) {
  return (
    escapeHtml(text.slice(0, offset)) +
    `<mark class="quoted-value ${tone}${compact ? " scalar" : ""}">${escapeHtml(snippet)}</mark>` +
    escapeHtml(text.slice(offset + snippet.length))
  );
}

export function highlightedProposal(text: string, type: string) {
  const value = singleValue(text, type);
  return value ? mark(text, value, text.indexOf(value), "confirmed", true) : escapeHtml(text);
}

// An evidence fragment ID identifies a requirement; only the verbatim quote locates its text.
export function highlightedQuote(text: string, evidence: Evidence, finding: Finding) {
  const quote = evidence.quote;
  const start = text.indexOf(quote);
  if (!text) return "";
  if (!quote || start < 0 || text.indexOf(quote, start + quote.length) !== -1) {
    return (
      '<mark class="quoted-value context" title="Источник указывает на этот пункт целиком">' +
      escapeHtml(text) +
      "</mark>"
    );
  }
  const value = singleValue(quote, finding.type);
  const snippet = value ?? quote;
  const offset = start + quote.indexOf(snippet);
  let tone = "confirmed";
  if (finding.verdict === "needs_expert") {
    tone = "uncertain";
  } else if (
    finding.verdict === "conflict" &&
    (evidence.role === "target_instruction" || evidence.role === "peer_instruction" || finding.type === "norm_limits")
  ) {
    tone = "disputed";
  } else if (
    evidence.role === "general_requirement" &&
    finding.evidence.some((item) => item.role === "exception")
  ) {
    tone = "context";
  }
  return mark(text, snippet, offset, tone, value !== undefined);
}

export function wordingDiff(before: string, after: string) {
  const tokens = (s: string) => s.match(/[\p{L}\p{M}\p{N}_]+|\s+|[^\s]/gu) ?? [];
  const parts = diffArrays(tokens(before), tokens(after), { timeout: 80 });
  if (!parts) return { before: escapeHtml(before), after: escapeHtml(after) };
  let oldText = "", newText = "";
  for (const part of parts) {
    const text = escapeHtml(part.value.join(""));
    if (part.removed) oldText += `<del class="quoted-value disputed">${text}</del>`;
    else if (part.added) newText += `<ins class="quoted-value confirmed">${text}</ins>`;
    else {
      oldText += text;
      newText += text;
    }
  }
  return { before: oldText, after: newText };
}
