"""Preserve Russian airworthiness directives as page-addressed, verbatim blocks."""
import re

from .calendar_dates import single_date

DIRECTIVE_NUMBER = r"(?:19|20)[0-9]{2}-[0-9]{3}-[0-9]{2}"
_POINT = re.compile(r"^[ \t]*(\d{1,2})([.)])[ \t]+(?=[А-ЯЁA-Z])")
_TABLE = re.compile(r"^таблица\s*№?\s*\d+[.\s]*$", re.I)
_FOOTER = re.compile(r"страница\s+\S+\s+из\s+\d+\.?$", re.I)


def directive_blocks(pages):
    parent = ""
    for page, original in enumerate(pages, 1):
        lines = original.splitlines(keepends=True)
        visible = [i for i, line in enumerate(lines) if line.strip()]
        buffer = []
        kind, locator = ("continuation", parent) if parent else ("context", "")
        for i, line in enumerate(lines):
            value = line.strip()
            point = _POINT.match(line)
            boundary = None
            if value and ((value.isdecimal() and i in {visible[0], visible[-1]}) or _FOOTER.fullmatch(value)):
                if body := "".join(buffer).strip():
                    yield page, kind, locator, body
                yield page, "footer", "", value
                buffer = []
                continue
            elif page == 1 and not parent and re.match(r"^Применимость\b", value, re.I):
                boundary = ("applicability", "")
            elif kind == "applicability" and re.match(r"^(?:Государство разработчика|Корректирующие действия|Предлага[ею])", value, re.I):
                boundary = ("context", "")
            elif _TABLE.fullmatch(value):
                parent = ""
                boundary = ("table", "")
            elif re.match(r"^Примечание\s*:", value, re.I):
                boundary = ("note", parent)
            elif re.match(r"^Приложение\s*:", value, re.I) or re.match(r"^Рис\.\s*\d+$", value):
                parent = ""
                boundary = ("context", "")
            elif point and kind != "table":
                if point[2] == ".":
                    parent = point[1]
                    boundary = ("point", parent)
                elif parent:
                    boundary = ("point", parent + "." + point[1])
            if boundary:
                if body := "".join(buffer).strip():
                    yield page, kind, locator, body
                buffer = []
                kind, locator = boundary
            buffer.append(line)
        if body := "".join(buffer).strip():
            yield page, kind, locator, body
        if kind in {"table", "context"}:
            parent = ""


def rosaviatsiya_record(pages, filename):
    heading = pages[0][:600] if pages else ""
    lines = heading.splitlines()
    title = next((i for i, line in enumerate(lines)
                  if "".join(line.upper().split()).replace("Ё", "Е") == "ДИРЕКТИВАЛЕТНОЙГОДНОСТИ"), None)
    identification = " ".join(lines[title + 1:title + 3]) if title is not None else ""
    number = re.search(r"№\s*(" + DIRECTIVE_NUMBER + r")\b", identification)
    registered_only = bool(pages) and all(
        re.fullmatch(r"Документ зарегистрирован[^\n]+\s+Страница\s+\d+\s+из\s+\d+\.\s+Страница создана:[^\n]+", p.strip())
        for p in pages)
    if not registered_only and not number:
        return None
    doc_id = filename.rsplit(".", 1)[0] if registered_only else f"ДЛГ {number[1]}"
    issue_line = identification[:number.start()].strip() if number else ""
    try:
        dated = single_date(issue_line)
    except ValueError:
        dated = None
    version = dated[0].isoformat() if dated else "не указана"
    rows = []
    used = set()
    clauses = {}
    applicability = []
    for page, kind, locator, text in directive_blocks(pages):
        # The printed top-level locator wins. Repetitions in attachments get a physical address.
        if kind == "point" and locator not in used:
            section = locator
        else:
            prefix = f"page-{page}"
            if locator:
                prefix += f"-p{locator}"
            section = prefix
            serial = 1
            while section in used:
                serial += 1
                section = f"{prefix}-b{serial}"
        used.add(section)
        issue = ""
        if kind == "continuation":
            issue = "Продолжение пункта на следующей странице. Условия требуют сверки с началом пункта."
        elif kind == "table":
            issue = "Таблица директивы. Применимость по строкам требует сверки с оригиналом."
        if kind in {"note", "continuation"} and locator in clauses:
            prior = clauses[locator]
            prior.setdefault("context_sections", []).append(section)
            # A temporary manual reference qualifies the inspection method only.
            method_note = re.fullmatch(
                r"примечание: до выпуска вышеуказанных работ рэ установленным порядком\s*-\s*"
                r"руководствоваться информационным письмом № [\d-]+ изм\.\d+ от \d{2}\.\d{2}\.\d{4}\.",
                " ".join(text.lower().split()))
            if not method_note:
                prior["uncertain_header"] = True
        if registered_only:
            issue = "Из PDF извлечён только регистрационный штамп. Основной текст требует распознавания."
        rows.append(dict(doc_id=doc_id, section_id=section, version=version, physical_page=page,
                         scope_quote=f"Page {page} of {len(pages)}", text=text, read_issue=issue,
                         role="ra_clause" if kind == "point" else "ra_context", priority=0,
                         object_id="", variant="", basis="", heading="", metadata_quotes=[], source_file=filename))
        if kind == "applicability":
            applicability.append(rows[-1])
        if kind == "point":
            clause = rows[-1]
            clauses[locator] = clause
            clause["heading"] = "\n".join(scope["text"] for scope in applicability)
            clause["context_sections"] = [scope["section_id"] for scope in applicability]
    return dict(doc_id=doc_id, version=version, sections=rows)
