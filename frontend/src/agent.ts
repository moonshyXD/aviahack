import { z } from "zod";
import { analysisDate, type Sample } from "./fixtures";

const id = z.uuid();
const evidence = z.object({
  doc_id: z.string(),
  version: z.string(),
  section_id: z.string(),
  quote: z.string(),
  role: z.string(),
  scope_quote: z.string().optional(),
  source_file: z.string().optional(),
});
const review = z.object({
  score: z.number().min(0).max(1),
  scale_max: z.number().positive().max(1).optional(),
  base_score: z.number().min(0).max(1).nullish(),
  uncertainty_minimum: z.number().min(0).max(1).nullish(),
  threshold: z.number().min(0).max(1),
  required: z.boolean(),
  reason_code: z.string(),
  question: z.string().nullish(),
});
const finding = z.object({
  original_context: z.array(z.object({ source_file: z.string(), doc_id: z.string(), version: z.string(),
    section_id: z.string(), text: z.string() })).optional(),
  case_id: z.string(),
  verdict: z.string(),
  reason: z.string(),
  type: z.string(),
  severity: z.string(),
  proposal: z.string().nullish(),
  recommended_months: z.number().nullish(),
  evidence: z.array(evidence),
  expert_review: review.nullish(),
});
const change = z.object({
  case_id: z.string(),
  before: finding.nullable(),
  after: finding.nullable(),
  reason: z.string().nullable(),
});
const coverageRow = z.object({
  source_file: z.string().optional(),
  doc_id: z.string().optional(),
  section_id: z.string().optional(),
  page: z.number().int().positive().optional(),
  reason: z.string(),
  quote: z.string().optional(),
  model_quotes: z.array(z.string()).optional(),
});
const coverage = z
  .object({
    recognized: z.array(z.object({
      doc_id: z.string(), section_id: z.string(), version: z.string(), source_file: z.string(),
      scope_quote: z.string(), quote: z.string(), description: z.string(), condition: z.string(),
    })).optional(),
    reconstructed: z.boolean().optional(),
    empty_reason: z.string().nullish(),
    unprocessed: z.array(coverageRow).default([]),
    context_pages: z.array(coverageRow).optional(),
  })
  .nullish();
const comparison = z.object({
  publication: z.string().nullable(), status: z.string(), uploads: z.array(z.string()),
  corpus_files: z.array(z.object({ key: z.string(), name: z.string(), sha256: z.string() })),
});
const diagnostics = z.object({ comparison: comparison.optional(), warnings: z.array(z.string()).default([]),
  llm_extraction: z.object({provider: z.string().nullable(), model: z.string().optional(), calls: z.number(),
    verified: z.array(z.unknown()).optional()}).optional(),
  retrieval: z.object({ warnings: z.array(z.string()) }).optional(), coverage });
const runReference = z.object({ run_id: id, set_id: id });
const run = runReference.extend({
  parent_run_id: id.nullable(),
  set_name: z.string().optional(),
  analysis_date: z.string(),
  report: diagnostics.extend({ findings: z.array(finding) }),
  index_status: z.string(),
  index_error: z.string().nullish(),
});
const file = z.object({
  name: z.string(),
  doc_id: z.string().nullable(),
  version: z.string().nullable(),
  provenance_kind: z.string().nullish(),
  collection: z.string().optional(),
  original_name: z.string().optional(),
  title: z.string().nullish(),
  source_url: z.string().nullish(),
  observed_at: z.string().nullish(),
});
const notice = z.object({
  id,
  run_id: id,
  set_id: id,
  case_id: z.string(),
  reason: z.string(),
  source_file: z.string(),
  section_id: z.string(),
  read_at: z.string().nullable(),
});
const preview = diagnostics.extend({ cards: z.array(change) });
const decisionAction = z.enum(["accepted", "rejected", "modified", "referred"]);
const editorialCase = z.object({
  case_id: z.string(),
  doc_id: z.string(),
  section_id: z.string(),
  version: z.string(),
  source_file: z.string(),
  original_text: z.string(),
  proposal: z.string(),
  question: z.string(),
  actions: z.array(decisionAction),
});
const decisionEvent = editorialCase.omit({ actions: true }).extend({
  id,
  run_id: id,
  previous_id: id.nullable(),
  action: decisionAction,
  editor: z.string(),
  created_at: z.string(),
  before_text: z.string(),
  after_text: z.string(),
});
const journal = z.object({
  run_id: id,
  set_id: id,
  head_id: id,
  cases: z.array(editorialCase),
  items: z.array(decisionEvent),
});
export type EditorialCase = z.infer<typeof editorialCase>;
export type Journal = z.infer<typeof journal>;
export type DecisionEvent = z.infer<typeof decisionEvent>;
export type DecisionAction = z.infer<typeof decisionAction>;
export interface DecisionRequest {
  operation_id: string;
  case_id: string;
  action: DecisionAction;
  previous_id: string | null;
  wording: string | null;
}
export type Evidence = z.infer<typeof evidence>;
export type Finding = z.infer<typeof finding>;
export type Change = z.infer<typeof change>;
export type Notice = z.infer<typeof notice>;
export type Diagnostic = z.infer<typeof diagnostics>;
export type Preview = z.infer<typeof preview>;
export type SourceFile = z.infer<typeof file>;
export type Snapshot = z.infer<typeof run> & { files: SourceFile[]; cards: Change[]; journal: Journal };
export class RequestError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request(
  path: string,
  signal: AbortSignal,
  body?: unknown,
  method = body === undefined ? "GET" : "POST",
) {
  let response: Response;
  try {
    response = await fetch(new URL("/api" + path, location.origin), {
      method,
      signal,
      cache: "no-store",
      headers: { "X-Analysis-Mode": "deepseek", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new RequestError(0, "Нет связи с сервисом сверки. Проверьте соединение и повторите запрос.");
  }
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null);
    const detail = z.object({ detail: z.string() }).safeParse(payload);
    throw new RequestError(
      response.status,
      detail.success ? detail.data.detail : "Сервис вернул ошибку " + response.status,
    );
  }
  return response;
}
async function json<T>(
  schema: z.ZodType<T>,
  path: string,
  signal: AbortSignal,
  body?: unknown,
  method?: string,
): Promise<T> {
  const response = await request(path, signal, body, method);
  const parsed = schema.safeParse(await response.json());
  if (!parsed.success) throw new RequestError(502, "Сервис прислал неполный ответ. Повторите сверку.");
  return parsed.data;
}
function encode(file: Sample) {
  const bytes = new TextEncoder().encode(file.text);
  return {
    name: file.name,
    content_base64: btoa(Array.from(bytes, (byte) => String.fromCharCode(byte)).join("")),
  };
}
const part = encodeURIComponent;
export function searchCorpus(query: string, signal: AbortSignal) {
  const page = z.object({
    doc_id: z.string(), locator_key: z.string(), address: z.object({ page: z.number().optional() }),
    source_filename: z.string(), source_url: z.string().nullable().optional(), text: z.string(),
  });
  return json(z.object({ items: z.array(page) }), "/corpus/search?q=" + part(query), signal);
}
export function loadCurrentCorpus(signal: AbortSignal) {
  return json(z.object({ run_id: id }), "/corpus/current", signal);
}
export function loadSets(signal: AbortSignal) {
  return json(z.object({ items: z.array(runReference.extend({ name: z.string() })) }), "/sets", signal);
}
export function createSet(name: string, files: Sample[], operationId: string, signal: AbortSignal) {
  return submitSet(name, analysisDate, files.map(encode), operationId, signal, false);
}
export interface UploadFile {
  name: string;
  content_base64: string;
  source_url?: string;
  observed_at?: string;
}
export function submitSet(name: string, date: string, files: UploadFile[], operationId: string, signal: AbortSignal, includeCorpus = true) {
  return json(runReference, "/sets", signal, {
    operation_id: operationId,
    name,
    analysis_date: date,
    ...(includeCorpus ? { include_corpus: true } : {}),
    files,
  });
}
export async function loadRun(runId: string, signal: AbortSignal): Promise<Snapshot> {
  const base = "/runs/" + part(runId);
  const [snapshot, files, cards, journal] = await Promise.all([
    json(run, base, signal),
    json(z.object({ items: z.array(file) }), base + "/files", signal),
    json(z.object({ items: z.array(change) }), base + "/cards", signal),
    loadJournal(runId, signal),
  ]);
  if (snapshot.run_id !== runId) throw new RequestError(502, "Сервис вернул другую сверку.");
  return { ...snapshot, files: files.items, cards: cards.items, journal };
}
export async function loadJournal(runId: string, signal: AbortSignal) {
  const response = await json(journal, "/runs/" + part(runId) + "/decisions", signal);
  if (response.run_id !== runId || response.items.some((item) => item.run_id !== runId))
    throw new RequestError(502, "Не совпала редакция журнала.");
  return response;
}
export function recordDecision(runId: string, body: DecisionRequest, signal: AbortSignal) {
  return json(decisionEvent, "/runs/" + part(runId) + "/decisions", signal, body);
}
export async function downloadReport(runId: string, format: "html" | "json" | "docx", signal: AbortSignal) {
  const response = await request("/runs/" + part(runId) + "/export/" + format, signal);
  return response.blob();
}
export function lastDecision(run: Snapshot, caseId: string) {
  return run.journal.items.filter((item) => item.case_id === caseId).at(-1);
}
function revisionBody(base: Snapshot, update: Sample) {
  return {
    analysis_date: analysisDate,
    base_run_id: base.run_id,
    file: encode(update),
    replace_name: update.name,
  };
}
export function previewRevision(base: Snapshot, update: Sample, signal: AbortSignal) {
  return json(
    preview,
    "/sets/" + part(base.set_id) + "/revision-preview",
    signal,
    revisionBody(base, update),
  );
}
export function publishRevision(base: Snapshot, update: Sample, operationId: string, signal: AbortSignal) {
  return json(runReference, "/sets/" + part(base.set_id) + "/revisions", signal, {
    ...revisionBody(base, update),
    operation_id: operationId,
  });
}
export function previewFile(base: Snapshot, date: string, file: UploadFile, replaceName: string | null, signal: AbortSignal) {
  return json(preview, "/sets/" + part(base.set_id) + "/revision-preview", signal,
    { base_run_id: base.run_id, analysis_date: date, file, replace_name: replaceName });
}
export function publishFile(base: Snapshot, date: string, file: UploadFile, replaceName: string | null, operation: string, signal: AbortSignal) {
  return json(runReference, "/sets/" + part(base.set_id) + "/revisions", signal,
    { base_run_id: base.run_id, analysis_date: date, file, replace_name: replaceName, operation_id: operation });
}
export function sourcePath(runId: string, name: string) {
  return "/runs/" + part(runId) + "/files/" + part(name);
}
export function originalExcerpt(runId: string, name: string, page: number | undefined, signal: AbortSignal) {
  return json(z.object({ text: z.string(), page: z.number().nullable(), truncated: z.boolean(), sha256: z.string(),
    method: z.enum(["text", "ocr", "partial"]).optional(), issue: z.string().optional() }),
    sourcePath(runId, name) + "/text" + (page === undefined ? "" : "?page=" + page), signal);
}
export async function sourceText(runId: string, name: string, signal: AbortSignal) {
  const bytes = new Uint8Array(await (await request(sourcePath(runId, name), signal)).arrayBuffer());
  if (bytes[0] === 0xff && bytes[1] === 0xfe) {
    return new TextDecoder("utf-16le").decode(bytes);
  }
  if (bytes[0] === 0xfe && bytes[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(bytes);
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1251").decode(bytes);
  }
}
export function fetchNotices(signal: AbortSignal) {
  return json(z.object({ items: z.array(notice) }), "/alerts", signal);
}
export function readNotice(noticeId: string, signal: AbortSignal) {
  return json(notice, "/alerts/" + part(noticeId) + "/read", signal, undefined, "PUT");
}
export function fetchCard(runId: string, caseId: string, signal: AbortSignal) {
  return json(change, "/runs/" + part(runId) + "/cards/" + part(caseId), signal);
}
