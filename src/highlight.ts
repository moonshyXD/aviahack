import type { Evidence, Finding } from "./agent";
import { escapeHtml } from "./ui";

// An evidence fragment ID identifies a requirement; only the verbatim quote locates its text.
export function highlightedQuote(text: string, evidence: Evidence, finding: Finding) {
  const quote = evidence.quote;
  const start = text.indexOf(quote);
  if (!quote || start < 0 || text.indexOf(quote, start + quote.length) !== -1) return escapeHtml(text);
  let snippet = quote;
  if (finding.type === "dates") {
    const intervals = Array.from(
      quote.matchAll(/\d+(?:[.,]\d+)?\s+(?:месяц(?:а|ев)?|months?)(?![\p{L}\p{N}])/giu),
    );
    if (intervals.length === 1) snippet = intervals[0][0];
  }
  const offset = start + quote.indexOf(snippet);
  const tone =
    finding.verdict === "needs_expert"
      ? "uncertain"
      : finding.verdict === "conflict" && evidence.role === "target_instruction"
        ? "disputed"
        : "confirmed";
  return (
    escapeHtml(text.slice(0, offset)) +
    '<mark class="quoted-value ' +
    tone +
    '">' +
    escapeHtml(snippet) +
    "</mark>" +
    escapeHtml(text.slice(offset + snippet.length))
  );
}
