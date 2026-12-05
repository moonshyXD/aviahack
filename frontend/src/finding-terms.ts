import type { Finding } from "./agent";
import { explainFinding, expertScoreHelp } from "./presentation";
import { termHelp } from "./ui";

export const types: Record<string, string> = {
  dates: "Даты и сроки",
  numeric: "Числовые значения",
  units: "Единицы измерения",
  revision: "Редакция",
  terminology: "Терминология",
  modality: "Обязательность",
  norm_limits: "Совместимость норм",
  norm_priority: "Приоритет нормы",
};
export const severities: Record<string, string> = {
  high: "Высокая",
  medium: "Средняя",
  low: "Низкая",
  review: "Уточняет эксперт",
  info: "Информационная",
};
export const verdicts: Record<string, string> = {
  compatible: "Согласовано",
  conflict: "Расхождение",
  needs_expert: "Нужен эксперт",
};

export function findingTerms(f: Finding, includeScore = true) {
  const severityReason: Record<string, string> = {
    review: "Агенту не хватило оснований для окончательного вывода. Пункт должен проверить специалист.",
    info: "Проверка подтвердила, что требования можно выполнить одновременно.",
    medium: "Правило сверки обнаружило противоречие, которое требует правки.",
  };
  const severityText = f.severity === "high" && f.type === "revision"
    ? "В пункте есть ссылка на устаревшую редакцию документа."
    : severityReason[f.severity] || "Эту категорию указал агент при сверке пункта.";
  return `<div class="finding-terms">${[
    termHelp("Тип", types[f.type] || f.type, "Что сравнивали в документах. " + explainFinding(f)),
    termHelp("Вывод", verdicts[f.verdict] || f.verdict, f.reason),
    termHelp("Критичность", severities[f.severity] || f.severity,
      severityText),
    includeScore ? expertScoreHelp(f) : "",
  ].join("")}</div>`;
}
