import { z } from "zod";
import { analysisDate, type Sample } from "./fixtures";

const id = z.uuid();
const evidence = z.object({
  doc_id: z.string(),
  version: z.string(),
  section_id: z.string(),
  quote: z.string(),
  role: z.string(),
  source_file: z.string().optional(),
});
const review = z.object({
  score: z.number().min(0).max(1),
  threshold: z.number().min(0).max(1),
  required: z.boolean(),
  reason_code: z.string(),
  question: z.string().nullish(),
});
const finding = z.object({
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
const coverage = z
  .object({
    empty_reason: z.string().nullish(),
    unprocessed: z
      .array(
        z.object({
          source_file: z.string().optional(),
          section_id: z.string().optional(),
          reason: z.string(),
        }),
      )
      .default([]),
  })
  .nullish();
const diagnostics = z.object({ warnings: z.array(z.string()).default([]), coverage });
const runReference = z.object({ run_id: id, set_id: id });
const run = runReference.extend({
  parent_run_id: id.nullable(),
  set_name: z.string().optional(),
  analysis_date: z.string(),
  report: diagnostics.extend({ findings: z.array(finding) }),
  index_status: z.string(),
  index_error: z.string().nullish(),
});
const file = z.object({ name: z.string(), doc_id: z.string().nullable(), version: z.string().nullable() });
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
    response = await fetch("/api" + path, {
      method,
      signal,
      cache: "no-store",
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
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
export function loadSets(signal: AbortSignal) {
  return json(z.object({ items: z.array(runReference.extend({ name: z.string() })) }), "/sets", signal);
}
export function createSet(name: string, files: Sample[], operationId: string, signal: AbortSignal) {
  return json(runReference, "/sets", signal, {
    operation_id: operationId,
    name,
    analysis_date: analysisDate,
    files: files.map(encode),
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
export function sourcePath(runId: string, name: string) {
  return "/runs/" + part(runId) + "/files/" + part(name);
}
export async function sourceText(runId: string, name: string, signal: AbortSignal) {
  return (await request(sourcePath(runId, name), signal)).text();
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
