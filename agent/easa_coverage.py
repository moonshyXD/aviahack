"""Describe evidence that still needs a reviewer, independently of comparison rules."""
import re


def describe_clause(text):
    body = re.split(r"(?im)^[ \t]*(?:Ref\. Publications:|Remarks:|Table \d+\s*[–—])", text, maxsplit=1)[0].strip()
    words = " ".join(body.split())
    reasons = []
    if re.search(r"\bis an acceptable (?:alternative )?method\b", words, re.I):
        reasons.append("Описан допустимый способ выполнения. Нужно проверить условия его применения.")
    elif re.search(r"\bit is allowed to\b", words, re.I):
        reasons.append("Описано разрешение на действие. Нужно проверить условия разрешения.")
    elif re.search(r"\b(?:within|no later than)\b", words, re.I):
        reasons.append("Указан срок. Применимость действия и точку отсчёта нужно проверить.")
    elif re.match(r"(?:If|Before|After|Unless|For Group)\b", words, re.I):
        reasons.append("Пункт зависит от условия. Его выполнение для этого комплекта не подтверждено.")
    for pattern, label in (
        (r"\bGroup\s+[0-9]+\b", "Группы"),
        (r"\b(?:within|no later than)\s+\d+\s+(?:calendar\s+)?(?:months?|days?|flight hours?)\b", "Срок в тексте"),
        (r"\bfrom the effective date of this AD\b|\bbefore (?:the )?next flight\b", "Условие по времени"),
        (r"\b[Tt]able\s+[0-9]+\b", "Нужна сверка со строкой таблицы"),
        (r"\bparagraph\s+\([\d.]+\)", "Ссылка на другой пункт"),
    ):
        spans = list(dict.fromkeys(m[0] for m in re.finditer(pattern, words, re.I)))
        if spans:
            reasons.append(f"{label}: {', '.join(spans)}.")
    if not reasons:
        reasons.append("Текст пункта прочитан. Не удалось выделить однозначное требование для сравнения.")
    return " ".join(reasons), body[:900]
