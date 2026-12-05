"""Downloads for a saved analysis. Rendering never reruns the agent."""
import json
import re
from collections import Counter
from html import escape
from io import BytesIO

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from .provenance import is_web_url
from .report_view import ReportView

MEDIA_TYPES = {
    "json": "application/json",
    "html": "text/html",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
LABELS = {
    "peer_bound": "Предел в инструкциях",
    "peer_instructions": "Расхождение между инструкциями",
    "norm_limits": "Совместимость норм", "norm_priority": "Приоритет нормы",
    "norm_comparison_removed": "Оснований для сравнения больше нет",
    "compatible": "Совместимо", "conflict": "Расхождение", "needs_expert": "Требуется решение эксперта",
    "dates": "Даты и сроки", "numeric": "Числовое значение", "units": "Единицы измерения",
    "revision": "Редакция", "terminology": "Терминология", "modality": "Обязательность",
    "high": "высокая", "medium": "средняя", "low": "низкая", "review": "уточняет эксперт", "info": "информационная",
    "decision_changed": "Решение изменилось", "instruction_removed": "Пункт удалён",
    "new_finding": "Новая находка", "evidence_lost": "Утрачено основание",
}
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def label(value):
    return LABELS.get(value, value or "не указано")


def paragraphs(saved):
    """Provide one ordered account of the saved evidence for both readable formats."""
    report = saved["report"]
    document_pages = {doc["name"]: doc["pages"] for doc in saved.get("files", []) if doc.get("pages")}

    def location_label(row):
        section = str(row.get("section_id", ""))
        if section == "unverified-document":
            return "документ целиком"
        if row.get("page"):
            return f"страница {row['page']}" if section.startswith("page-") else f"пункт {section}, страница {row['page']}"
        page = document_pages.get(row.get("source_file"), {}).get(section)
        return f"страница {page}" if page else f"пункт {section}"
    yield "title", "Отчёт о сверке документов"
    if saved.get("run_id"):
        yield "p", "Прогон " + str(saved["run_id"])
    if date := saved.get("analysis_date"):
        yield "p", "Дата анализа: " + str(date)
    if comparison := report.get("comparison"):
        yield "p", f"Сверка внутри загрузки и с корпусом. Файлов загрузки: {len(comparison['uploads'])}."
        yield "p", "Публикация корпуса: " + (comparison.get("publication") or "недоступна")
        for source in comparison["corpus_files"]:
            yield "source", f"Корпус · {source['name']} · SHA-256 {source['sha256']} · файл прогона {source['key']}"
    if generation := report.get("snapshot"):
        yield "p", "Снимок источников: " + generation
    if parent := saved.get("parent_run_id"):
        yield "p", "Предыдущий прогон: " + str(parent)

    findings = report.get("findings", [])
    counts = Counter(f.get("verdict") for f in findings)
    yield "h2", "Результат"
    if report.get("analysis_mode") == "template":
        yield "p", "Режим сверки — по шаблону."
    if report.get("llm_extraction", {}).get("provider"):
        llm = report["llm_extraction"]
        yield "p", (f"Разбор DeepSeek ({llm['model']}). Запросов: {llm['calls']}. "
                    f"Пунктов с проверенными полями модели: {len(llm['verified'])}.")
    yield "p", " · ".join(f"{label(code)} — {counts[code]}" for code in ("conflict", "compatible", "needs_expert"))
    coverage = report.get("coverage") or {}
    if "total_sections" in coverage:
        yield "p", f"Пунктов в комплекте: {coverage['total_sections']}"
    if coverage.get("empty_reason"):
        yield "p", coverage["empty_reason"]
    for fact in coverage.get("recognized", []):
        yield "p", f"{fact['source_file']} · п. {fact['section_id']} · {fact['scope_quote']} — {fact['description']}"
        if fact.get("condition"):
            yield "p", fact["condition"]
        yield "quote", fact["quote"]
    for row in coverage.get("unprocessed", []):
        yield "p", f"Требует разбора: {row.get('source_file') or row.get('doc_id')}, {location_label(row)}. {row.get('reason') or ''}"
    for warning in report.get("warnings", []):
        yield "p", str(warning)

    yield "h2", "Документы и источники"
    # The file registry includes uploads for which text extraction failed. Corpus runs can have no uploads.
    documents = {}
    for doc in [*saved.get("files", []), *report.get("documents", [])]:
        name = doc.get("source_file") or doc.get("name")
        key = (name, doc.get("doc_id"), doc.get("version"))
        documents[key] = {**documents.get(key, {}), **doc}
    for (name, doc_id, version), doc in documents.items():
        yield "h3", str(name or doc_id or "Документ")
        if doc_id or version:
            yield "p", " · ".join(filter(None, (str(doc_id or ""), "Редакция " + str(version) if version else "")))
        if doc.get("title"):
            yield "p", str(doc["title"])
        if doc.get("provenance_kind") == "user":
            yield "p", "Сведения об источнике указаны при загрузке."
        if url := doc.get("source_url"):
            yield "url", str(url)
        if observed := doc.get("observed_at"):
            yield "p", "Источник зафиксирован: " + str(observed)
        if str(name).lower().endswith(".pdf"):
            if not url:
                yield "p", "Адрес источника не указан."
            if not observed:
                yield "p", "Время наблюдения не указано."
        if digest := doc.get("sha256"):
            yield "p", "SHA-256: " + str(digest)

    yield "h2", "Проверенные требования"
    if not findings:
        yield "p", "В сохранённом отчёте нет карточек."
    for f in findings:
        yield "h3", f"{f['case_id']} · {label(f.get('verdict'))}"
        yield "p", f"{label(f.get('type'))} · Критичность: {label(f.get('severity'))} · Уверенность: {label(f.get('confidence'))}"
        if rule := f.get("rule_id"):
            yield "p", "Применённое правило: " + rule
        if reason := f.get("reason"):
            yield "p", reason
        if f.get("verdict") == "conflict" and (proposal := f.get("proposal")):
            yield "p", "Предложение: " + proposal
        elif f.get("verdict") == "conflict" and f.get("recommended_months") is not None:
            yield "p", f"Рекомендуемый срок: {f['recommended_months']} мес."
        review = f.get("expert_review") or {}
        if review.get("required"):
            yield "p", "Требуется решение эксперта. " + (review.get("question") or "")
        for e in f.get("evidence", []):
            location = [e.get("source_file") or e.get("doc_id"), location_label(e)]
            if e.get("version"):
                location.append("редакция " + str(e["version"]))
            yield "source", " · ".join(filter(None, location))
            yield "quote", e["quote"]
            if e.get("scope_quote"):
                yield "quote", e["scope_quote"]
    if report.get("alerts"):
        yield "h2", "Изменения после смены редакции"
        for alert in report["alerts"]:
            yield "h3", f"{alert['case_id']} · {label(alert.get('reason'))}"
            for key, name in (("before", "До изменения"), ("after", "После изменения")):
                f = alert.get(key)
                yield "p", f"{name}: {label(f.get('verdict')) if f else 'пункт отсутствует'}"

    yield "h2", "Журнал решений редактора"
    decisions = saved.get("decisions", [])
    if not decisions:
        yield "p", "По этой сверке пока нет записанных решений."
    actions = {"accepted": "Принято", "rejected": "Отклонено", "modified": "Изменено", "referred": "Передано на проверку"}
    for event in decisions:
        yield "h3", f"{event['case_id']} · {actions[event['action']]}"
        yield "p", f"{event['created_at']} · {event['editor']} · {event['source_file']} · редакция {event['version']}"
        yield "p", "Исходный текст: " + event["original_text"]
        if event["proposal"]:
            yield "p", "Предложение агента: " + event["proposal"]
        yield "p", "До решения: " + event["before_text"]
        yield "p", "После решения: " + event["after_text"]
        if event["question"]:
            yield "p", "Вопрос эксперту: " + event["question"]


def html_report(blocks):
    tags = {"title": "h1", "h2": "h2", "h3": "h3", "p": "p", "source": "p", "quote": "blockquote", "url": "p"}
    parts = ['<!doctype html><html lang="ru"><meta charset="utf-8"><title>Отчёт о сверке документов</title>',
             '<style>body{font:16px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#17233a;overflow-wrap:anywhere}h2{border-bottom:1px solid #ccc}h3{margin-bottom:.2em}p{margin:.4em 0}blockquote{white-space:pre-wrap;border-left:3px solid #6392b1;margin:.5em 0;padding-left:1em}.source{font-weight:600}h2,h3,.source{break-after:avoid}</style><main>']
    for kind, value in blocks:
        tag = tags[kind]
        content = escape(value)
        if kind == "url" and is_web_url(value):
            content = f'<a href="{content}">{content}</a>'
        parts.append(f'<{tag} class="{kind}">{content}</{tag}>')
    parts.append("</main></html>")
    return "\n".join(parts).encode("utf-8")


def word_report(blocks):
    document = Document()
    document.core_properties.title = "Отчёт о сверке документов"
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    document.styles["Normal"].font.size = Pt(11)
    styles = {"title": "Title", "h2": "Heading 1", "h3": "Heading 2", "quote": "Quote"}
    for kind, value in blocks:
        value = INVALID_XML.sub("\ufffd", value.replace("\r\n", "\n").replace("\r", "\n"))
        paragraph = document.add_paragraph(style=styles.get(kind, "Normal"))
        run = paragraph.add_run(value)
        if kind == "source":
            run.bold = True
        if kind == "url" and is_web_url(value):
            link = OxmlElement("w:hyperlink")
            link.set(qn("r:id"), document.part.relate_to(value, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
            run.underline = True
            link.append(run._r)
            paragraph._p.append(link)
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def render_report(saved, fmt):
    view = ReportView(saved)
    if fmt == "json":
        rows = [row for finding in saved["report"]["findings"] for row in view.rows(finding)]
        return json.dumps({"findings": rows}, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    if fmt == "html":
        return html_report(paragraphs(view.readable(saved)))
    if fmt == "docx":
        return word_report(paragraphs(view.readable(saved)))
    raise ValueError(f"Неизвестный формат отчёта: {fmt}")
