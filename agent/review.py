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
    base_score: float | None = None
    uncertainty_minimum: float | None = None
    scale_max: float = 1.0


@dataclass(frozen=True)
class ReviewPolicy:
    version: str
    threshold: float
    uncertainty_floor: float
    base_scores: Mapping[str, float]
    scale_max: float = 1.0

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("Шкале участия эксперта нужна версия.")
        if not isinstance(self.base_scores, Mapping) or self.base_scores.keys() != QUESTIONS.keys():
            raise ValueError("Требуются веса для всех шести типов расхождений.")
        values = (self.threshold, self.uncertainty_floor, *self.base_scores.values())
        if type(self.scale_max) not in (int, float) or not 0 < self.scale_max <= 1:
            raise ValueError("Недопустимый максимум шкалы.")
        if any(type(v) not in (int, float) or not 0 <= v <= self.scale_max for v in values):
            raise ValueError("Значения шкалы участия эксперта должны лежать между нулём и максимумом шкалы.")
        if not 0 < self.threshold <= self.uncertainty_floor:
            raise ValueError("Порог должен быть положительным и не превышать минимум для неопределённости.")
        object.__setattr__(self, "base_scores", MappingProxyType(dict(self.base_scores)))

    def assess(self, category: str, verdict: str, cause: str = "", question: str = "") -> ExpertReview:
        base = self.base_scores[category]
        if cause == "wording_interpretation":
            minimum, code = self.threshold, cause
        elif cause:
            minimum, code = self.uncertainty_floor, cause
        elif verdict == "compatible":
            base, minimum, code = 0.0, 0.0, "verified_match"
        elif verdict == "conflict":
            minimum, code = 0.0, "conflict_" + category
        else:
            minimum, code = self.uncertainty_floor, "insufficient_evidence"
        score = max(base, minimum)
        required = score >= self.threshold
        return ExpertReview(score, self.threshold, required, code,
                            (question or QUESTIONS[category]) if required else None, self.version,
                            base_score=base, uncertainty_minimum=minimum, scale_max=self.scale_max)
