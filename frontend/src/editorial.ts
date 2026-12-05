import { newOperationId } from "./operation-id";
import * as api from "./agent";

export const decisionLabels: Record<api.DecisionAction, string> = {
  accepted: "Принято",
  rejected: "Отклонено",
  modified: "Изменено",
  referred: "Вопрос эксперту сохранён",
};
// Referrals preserve the wording in effect when the question was sent.
export function reviewWording(run: api.Snapshot, c: api.EditorialCase, throughId?: string) {
  let text = c.proposal;
  let label = "Предлагаемая правка";
  for (const event of run.journal.items) {
    if (event.case_id !== c.case_id) continue;
    if (event.action !== "referred") {
      text = event.action === "rejected" ? c.proposal : event.after_text;
      label = event.action === "modified" || text !== c.proposal ? "Ваша формулировка" : "Предлагаемая правка";
    }
    if (event.id === throughId) break;
  }
  return { text, label };
}
export function prepareDecision(
  run: api.Snapshot,
  caseId: string,
  action: api.DecisionAction,
  wording: string | null = null,
  previousId: string | null = api.lastDecision(run, caseId)?.id ?? null,
): api.DecisionRequest {
  return {
    operation_id: newOperationId(),
    case_id: caseId,
    action,
    previous_id: previousId,
    wording,
  };
}
export async function saveDecision(run: api.Snapshot, request: api.DecisionRequest, signal: AbortSignal) {
  const event = await api.recordDecision(run.run_id, request, signal);
  signal.throwIfAborted();
  if (event.run_id !== run.run_id || event.case_id !== request.case_id || event.id !== request.operation_id)
    throw Error("Сервис подтвердил решение для другого пункта.");
  if (!run.journal.items.some((item) => item.id === event.id)) run.journal.items.push(event);
  return event;
}
