from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


QUESTIONS = {
    "units": "В каких единицах задано обязательное значение?",
    "revision": "Какая редакция и какой её пункт действуют на дату проверки?",
    "numeric": "Какое числовое ограничение действует для этого объекта?",
    "dates": "Какой срок установлен для этого объекта и операции?",
    "terminology": "Обозначают ли термины из двух цитат одно и то же в этих документах?",
    "modality": "Какое действие в этих условиях обязательно, разрешено или запрещено?",
}


@dataclass(frozen=True)
class ExpertReview:
    score: float
    threshold: float
    required: bool
    reason_code: str
    question: str | None
    policy_version: str


@dataclass(frozen=True)
class ReviewPolicy:
    version: str
    threshold: float
    uncertainty_floor: float
    base_scores: Mapping[str, float]

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("Шкале участия эксперта нужна версия.")
        if not isinstance(self.base_scores, Mapping) or self.base_scores.keys() != QUESTIONS.keys():
            raise ValueError("Требуются веса для всех шести типов расхождений.")
        values = (self.threshold, self.uncertainty_floor, *self.base_scores.values())
        if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in values):
            raise ValueError("Значения шкалы участия эксперта должны лежать в диапазоне от 0 до 1.")
        if not 0 < self.threshold <= self.uncertainty_floor:
            raise ValueError("Порог должен быть положительным и не превышать минимум для неопределённости.")
        object.__setattr__(self, "base_scores", MappingProxyType(dict(self.base_scores)))

    def assess(self, category: str, verdict: str, cause: str = "", question: str = "") -> ExpertReview:
        base = self.base_scores[category]
        if cause == "wording_interpretation":
            score, code = max(base, self.threshold), cause
        elif cause:
            score, code = max(base, self.uncertainty_floor), cause
        elif verdict == "compatible":
            score, code = 0.0, "verified_match"
        elif verdict == "conflict":
            score, code = base, "conflict_" + category
        else:
            score, code = max(base, self.uncertainty_floor), "insufficient_evidence"
        required = score >= self.threshold
        return ExpertReview(score, self.threshold, required, code,
                            (question or QUESTIONS[category]) if required else None, self.version)
