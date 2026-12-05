"""Read local text-bearing documents and retain their section and file addresses."""

from collections import Counter
import codecs
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from .easa import easa_record
from .rosaviatsiya import PROGRAMME
from .rosaviatsiya_pdf import rosaviatsiya_record
from .ports import Section
from .calendar_dates import DATE_TOKEN, parse_date, single_date


@dataclass(frozen=True)
class DocumentSection(Section):
    role: str
    object_id: str
    variant: str
    priority: int
    basis: str
    heading: str
    columns: tuple[tuple[str, str], ...] = ()
    condition: str = ""
    ambiguous_variant: str = ""
    context_sections: tuple[str, ...] = ()
    uncertain_header: bool = False
    version_quote: str = ""
    clause_heading: str = ""


DOCUMENT_TYPES = {
    "work instruction": ("instruction", 0), "instruction": ("instruction", 0),
    "regulation": ("general", 0), "standard": ("general", 0),
    "инструкция": ("instruction", 0), "руководство": ("instruction", 0),
    "федеральные авиационные правила": ("general", 3), "регламент": ("general", 1), "стандарт": ("general", 2),
    "норматив": ("general", 3), "нормативный документ": ("general", 3), "нормативный акт": ("general", 3),
    "положение": ("general", 0), "технологическая карта": ("instruction", 0), "приложение": ("exception", 0),
    "дополнение": ("exception", 0), "протокол": ("general", 0),
}
MARKDOWN_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+", re.M)
TYPES = "|".join(sorted(DOCUMENT_TYPES, key=len, reverse=True))
TITLE = re.compile(rf"^(?:(?:тип(?: документа)?|вид(?: документа)?|документ|название(?: документа)?|наименование(?: документа)?)\s*:\s*)?(?:(?:внутренняя|рабочая|технологическая|эксплуатационная|техническая|технический|отраслевой|государственный)\s+)?(?P<kind>{TYPES})\b", re.I)
CODE = r"(?:[A-ZА-ЯЁ]{1,12}(?:[-‑–/][A-Za-zА-Яа-яЁё0-9]+)+(?:\.\d+)*|[A-ZА-ЯЁ]{1,8}\d+(?:\.\d+)*)"
NUMBER = re.compile(r"^[ \t]*(?:(?:п\.|пункт)\s*)?(\d+(?:\.\d+)*)(?:[.)](?=\s|$)|(?=\s|$))[ \t]*", re.I | re.M)
VERSION = re.compile(r"\b(?:редакци[яи]|ред\.|версия|version)(?:\s+от)?\s*[:№]?\s*(\d+(?:[.\-/]\d+)*|[A-ZА-ЯЁ](?!\w))\b", re.I)
EFFECTIVE = re.compile(r"(?:действует\s+с|вступает\s+в\s+силу\s+с|(?:дата\s+)?вступления\s+в\s+силу|введ[её]н[ао]?\s+с|начало\s+действия|effective_from)\s*[:=]?\s*(\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{4})", re.I)
ID_FIELD = re.compile(r"^(?:doc_id|id(?: документа)?|код(?: документа)?|шифр(?: документа)?|идентификатор(?: документа)?|обозначение(?: документа)?)\s*[:=]\s*(.+)$", re.I)
OBJECT_FIELD = re.compile(r"^(?:объект(?: контроля| проверки)?|изделие|object|object_id)\s*[:=]\s*(.+)$", re.I)
VARIANT_FIELD = re.compile(r"^(?:исполнение|модификация|вариант|variant)\s*[:=]\s*(.+)$", re.I)
BASIS_FIELD = re.compile(r"^(?:основание|нормативное основание|ссылочный документ|basis|reference)\s*:\s*(.+)$", re.I)


def read_docx(path: Path) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with ZipFile(path) as archive:
            document = ElementTree.fromstring(archive.read("word/document.xml"))
    except (KeyError, BadZipFile, ElementTree.ParseError, RuntimeError) as error:
        raise ValueError(f"{path.name}: не удалось прочитать основной текст DOCX.") from error

    def blocks(node):
        if node.tag == ns + "p":
            fragments = []
            for element in node.iter():
                if element.tag == ns + "t" and element.text:
                    fragments.append(element.text)
                elif element.tag in (ns + "tab", ns + "br", ns + "cr"):
                    fragments.append("\t" if element.tag == ns + "tab" else "\n")
            yield "".join(fragments)
        elif node.tag == ns + "tr":
            yield "\t".join("\n".join(blocks(cell)) for cell in node.findall(ns + "tc"))
        else:
            for child in node:
                yield from blocks(child)

    return "\n".join(blocks(document))


def read_pdf_pages(path: Path) -> tuple[list[str], list[str]]:
    from .pdf_reader import read_pages
    readings = read_pages(path)
    return [p.text for p in readings], page_warnings(path, readings)


def page_warnings(path, readings):
    return [f"{path.name}, стр. {i}: {p.issue}" for i, p in enumerate(readings, 1) if p.issue]


def read_pdf(path: Path) -> tuple[str, list[str]]:
    pages, warnings = read_pdf_pages(path)
    return "\n".join(pages), warnings


def read_text(path: Path) -> tuple[str, list[str]]:
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        data = path.read_bytes()
        warnings = []
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            text = data.decode("utf-16")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1251")
                if not re.search(r"[А-Яа-яЁё]", text):
                    raise ValueError(f"{path.name}: неизвестная кодировка текстового файла.")
                warnings.append(f"{path.name}: текст прочитан в Windows-1251.")
        if re.search(r"[\x00-\x08\x0e-\x1f\x7f-\x9f]", text):
            raise ValueError(f"{path.name}: управляющие байты в текстовом файле.")
        return text, warnings
    if suffix == ".docx":
        return read_docx(path), []
    if suffix == ".pdf":
        return read_pdf(path)
    raise ValueError(f"{path.name}: поддерживаются TXT, Markdown (.md), DOCX, PDF и снимок JSON.")


def title_id(suffix: str) -> str:
    quoted = re.match(r'[«"]([^»"]+)[»"]', suffix)
    if quoted:
        return quoted[1]
    identifier = re.match(rf"(?:(?i:организации|предприятия)\s+)?({CODE}|[A-ZА-ЯЁ]{{1,8}})(?=$|[,;(.\s])", suffix)
    return identifier[1] if identifier else ""


AMENDMENT_ACTION = re.compile(r"\b(отменить|исключить|сохранить|дополнить|добавить)\b", re.I)
LOCATOR = r"\d+(?:\.\d+)*"
POINT = r"(?:пункт(?:ы|а)?\s+|пп?\.\s*)"
LOCATORS = re.compile(rf"{POINT}{LOCATOR}(?:(?:\s*,\s*(?:и\s+)?|\s+(?:и|а также)\s+)(?:{POINT})?{LOCATOR})*", re.I)


def amendment_actions(line: str, fields: dict) -> bool:
    actions = list(AMENDMENT_ACTION.finditer(line))
    for i, action in enumerate(actions):
        verb = action[1].casefold()
        if verb in {"дополнить", "добавить"}:
            continue
        end = actions[i + 1].start() if i + 1 < len(actions) else len(line)
        body = re.sub(r"(?:\s+и|\s+а также)?[\s,;.]*$", "", line[action.end():end].strip())
        if not LOCATORS.fullmatch(body) or re.search(r"\bне\s*$", line[:action.start()], re.I):
            fields["amendment_uncertain"] = True
            continue
        key = "retained" if verb == "сохранить" else "removed"
        fields[key] = tuple(dict.fromkeys((*fields[key], *re.findall(LOCATOR, body))))
    return bool(actions)


def header_metadata(header: str, path: Path) -> tuple[dict, list[tuple[int, str]]]:
    fields = dict(doc_id="", version="", effective_from="", effective_until="", edition_text="", effective_quote="",
                  amendment_base="", removed=(), retained=(), amendment_uncertain=False,
                  role="", priority=0, object_id="", variant="", basis="", heading="", title_scope="", title_quote="", metadata_quotes=[])
    remaining = []
    markdown = path.suffix.lower() == ".md"
    for i, raw in enumerate(header.splitlines(), 1):
        line = (MARKDOWN_HEADING.sub("", raw) if markdown else raw).strip()
        if not line:
            continue
        title = TITLE.match(line)
        # A coded title may declare its document type after the dash.
        coded_title = re.fullmatch(rf"(?:\([^()]*\)\s*)?({CODE})\s+[—–-]\s+(.+)", line) if markdown else None
        if coded_title and (declared := TITLE.match(coded_title[2])):
            title = declared
            fields["doc_id"] = fields["doc_id"] or coded_title[1]
        if title:
            fields["heading"] = line
            qualifier = re.search(r"\b(?:для|кроме|за исключением|при|если|только|без|после|в период|во время|на время|в условиях)\s+.+", line, re.I)
            if qualifier:
                fields["title_scope"], fields["title_quote"] = qualifier[0], raw.strip()
            fields["role"], fields["priority"] = DOCUMENT_TYPES[title["kind"].casefold()]
            suffix = line[title.end():].strip(" №:-—")
            if not fields["doc_id"]:
                fields["doc_id"] = title_id(suffix)
        consumed = bool(title) or bool(re.match(r"^таблица\s+\d+\s*[.—:]\s*\D+$", line, re.I))
        consumed = consumed or bool(re.fullmatch(r"created_for_testing\s*:\s*(?:true|false)", line, re.I))
        document_id = re.fullmatch(rf"(?i:документ)\s*:\s*({CODE})", line)
        if document_id:
            fields["doc_id"] = document_id[1]
            consumed = True
        for key, pattern in (("doc_id", ID_FIELD), ("object_id", OBJECT_FIELD),
                             ("variant", VARIANT_FIELD), ("basis", BASIS_FIELD)):
            match = pattern.match(line)
            if match:
                fields[key] = match[1].strip(" .«»\"")
                consumed = True
                break
        if title or re.match(r"^(?:редакция\b|версия\b|ред\.|version\b)", line, re.I):
            version = VERSION.search(line)
            if version:
                fields["version"] = version[1]
                fields["edition_text"] = line
                consumed = True
        effective = EFFECTIVE.search(line)
        if effective and (title or consumed or effective.start() == 0):
            value = effective[1]
            if "." in value:
                value = "-".join(reversed(value.split(".")))
            fields["effective_from"] = date.fromisoformat(value).isoformat()
            fields["effective_quote"] = line
            consumed = True
        dated = single_date(line)
        if dated and re.match(r"^(?:effective_to\s*[:=]|действует\s+(?:до|по)\b)", line, re.I):
            fields["effective_until"] = (dated[0] + timedelta(days=1)).isoformat()
            consumed = True
        if re.match(r"^(?:опубликован[оа]?\b|дата публикации\s*:|(?:с\s+.+?\s+)?полностью заменяет\s+)", line, re.I):
            if dated and re.match(r"^с\s+", line, re.I):
                fields["effective_from"] = dated[0].isoformat()
                fields["effective_quote"] = line
            consumed = True
        amendment = re.search(r"\b(?:дополняет|вносит изменения в)\s+редакцию\s*[№:]?\s*(\d+(?:\.\d+)*)", line, re.I)
        if amendment:
            fields["amendment_base"] = amendment[1]
            consumed = True
        if fields["amendment_base"]:
            consumed = amendment_actions(line, fields) or consumed
        if consumed:
            fields["metadata_quotes"].append(line)
        if not consumed or (title and re.search(r"\b(?:устанавливает|предписывает|требует)\b", line, re.I)):
            remaining.append((i, raw))
    fields["doc_id"] = fields["doc_id"] or (path.name if markdown else path.stem)
    return fields, remaining


TABLE_LABEL = re.compile(
    r"пункт|номер|идентификатор|объект|изделие|агрегат|узел|исполнение|параметр|характеристика|значение|"
    r"требование|основание|источник|единиц|масса|зазор|толщина|диаметр|интервал|предельн|допуск|^№|"
    r"наименование|примечание|документ|величина|вариант|модификация|модель|ссылк|результат|^код|^ед\.\s*изм", re.I)


def table_cells(line: str, separator: str) -> list[str]:
    if separator == "spaces":
        return re.split(r"\s{2,}", line.strip())
    return [cell.strip() for cell in line.strip().strip("|").split(separator)]


def split_sections(text: str, physical_lines=(), ignored_lines=()) -> tuple[str, list[dict], list[str]]:
    header, rows, table_headers = [], [], []
    labels = []
    separator = ""
    current = None
    started = False
    for i, line in enumerate(text.splitlines(keepends=True), 1):
        if i - 1 in ignored_lines:
            current, labels, separator = None, [], ""
            if not started:
                header.append("\n")
            continue
        location = {"physical_page": physical_lines[i-1]} if physical_lines else {}
        possible = next((sep for sep in ("|", "\t", ";") if sep in line), "")
        if not possible and re.search(r" {2,}", line.strip()):
            possible = "spaces"
        cells = table_cells(line, possible) if possible else []
        marker = NUMBER.match(line)
        header_cells = table_cells(line[marker.end():], possible) if marker and possible else cells
        if len(header_cells) >= 2 and all(TABLE_LABEL.search(cell) and not re.search(r"\d", cell) for cell in header_cells):
            if current and "\n" not in current["text"].strip() and len(current["text"].split()) <= 7:
                title = current["text"].strip()
                if re.match(r"^(?:таблица|перечень|параметры|показатели|контроль)\b", title, re.I) and not re.search(r"\d|долж|требу|обяз|запрещ|нельзя", title, re.I):
                    table_headers.append(title)
                    rows.remove(current)
            labels, separator = header_cells, possible
            table_headers.append(line.strip())
            current = None
            started = True
            continue
        if separator and possible == separator:
            if re.fullmatch(r"[\s|:;+\-–]+", line):
                continue
            if marker and separator == "spaces":
                cells = table_cells(line[marker.end():], separator)
                if re.search(r"пункт|^№|^номер", labels[0], re.I):
                    cells.insert(0, marker[1])
            if len(cells) == len(labels):
                columns = tuple(zip(labels, cells))
                ident = next((value for label, value in columns if re.search(r"пункт|^№|^номер", label, re.I)), "")
                ident = re.sub(r"^(?:п\.|пункт)\s*", "", ident, flags=re.I).rstrip(".)")
                rows.append(dict(section_id=ident or (marker[1] if marker else f"абзац-{i}"),
                                 text=line.strip(), columns=columns, **location))
                current = None
                continue
        if line.strip():
            labels, separator = [], ""
        marker = NUMBER.match(line)
        if marker:
            current = dict(section_id=marker[1], text=line[marker.end():], **location)
            rows.append(current)
            started = True
        elif current is not None:
            current["text"] += line
            if location and line.strip() and current["physical_page"] != location["physical_page"]:
                current["end_page"] = location["physical_page"]
        elif not started:
            header.append(line)
        elif line.strip():
            rows.append(dict(section_id=f"абзац-{i}", text=line.strip(), **location))
    return "".join(header), rows, table_headers


def document_record(path: Path) -> tuple[dict, list[str]]:
    if path.suffix.lower() != ".pdf":
        text, warnings = read_text(path)
        if not text.strip():
            raise ValueError(f"{path.name}: отсутствует извлекаемый текст.")
        layout = None
        if path.suffix.lower() == ".md":
            from .markdown_sections import markdown_blocks
            layout = markdown_blocks(text)
        if layout is None or (not layout.sections and not layout.ignored_lines):
            directive = easa_record(text, path.name)
            if directive is not None:
                return directive, warnings
        return generic_record(path, text, warnings, markdown_layout=layout)

    from .pdf_reader import read_pages
    readings = read_pages(path)
    pages = [result.text for result in readings]
    warnings = page_warnings(path, readings)
    text = "\n".join(pages)
    if not text.strip():
        raise ValueError(" ".join(warnings) or f"{path.name}: отсутствует извлекаемый текст.")
    record = rosaviatsiya_record(pages, path.name) or easa_record(text, path.name, physical_pages=pages)
    if record is None:
        # Count exactly the lines of the joined string, including a separator
        # after pages whose extracted text already ends in a newline.
        physical_lines = [i for i, page in enumerate(pages, 1)
                          for _ in (page + ("\n" if i < len(pages) else "")).splitlines(keepends=True)]
        record, warnings = generic_record(path, text, warnings, physical_lines)
    for row in record["sections"]:
        start = row.get("physical_page")
        involved = readings[start-1:row.get("end_page", start)] if start else readings
        trouble = next((p.issue for p in involved if p.issue), "")
        # Header and scope may qualify the entire document.
        if trouble or readings[0].issue:
            row.update(role="pdf_uncertain", read_issue=trouble or readings[0].issue)
    return record, warnings


def generic_record(path, text, warnings, physical_lines=(), markdown_layout=None):
    markdown = path.suffix.lower() == ".md"
    text, structured, ignored = markdown_layout or (text, None, ())
    header, body_rows, table_headers = split_sections(text, physical_lines, ignored)
    if structured is not None:
        body_rows.extend(structured)
    programme_header = MARKDOWN_HEADING.sub("", header) if markdown else header
    programme = PROGRAMME.search(programme_header) and re.search(r"^основание для сверки:[^\n]*росавиации\b", programme_header, re.I | re.M)
    meta, remaining = header_metadata("" if programme else header, path)
    if programme:
        meta.update(role="ra_programme", heading=programme_header.strip())
        remaining = []
    # A validity period in one clause cannot establish the date of unrelated clauses.
    if meta["version"] and len(body_rows) == 1:
        validity = re.match(r"(С|По)\s+(" + DATE_TOKEN + r")(?:\s+года)?\s+включительно\b", body_rows[0]["text"].strip(), re.I)
        if validity:
            end = validity[1].lower() == "по"
            field = "effective_until" if end else "effective_from"
            day = parse_date(validity[2]) + timedelta(days=int(end))
            if not meta[field]:
                meta[field] = day.isoformat()
    meta["metadata_quotes"].extend(table_headers)
    identity = dict(doc_id=meta["doc_id"], version=meta["version"] or "не указана")
    context = {k: meta[k] for k in ("role", "object_id", "variant", "priority", "basis", "heading", "metadata_quotes")}
    if meta["role"] == "instruction" and re.search(r"\bEASA AD\b", meta["basis"], re.I):
        repeated = any(len({m[1].strip().casefold() for line in header.splitlines()
                            if (m := pattern.match(line.strip()))}) > 1
                       for pattern in (OBJECT_FIELD, VARIANT_FIELD, BASIS_FIELD))
        context["uncertain_header"] = bool(remaining) or repeated
    context.update(identity, source_file=path.name)
    rows = []
    if programme:
        rows.append(dict(context, section_id="heading", role="ra_context", text=header.strip()))
    if meta["edition_text"]:
        rows.append(dict(context, section_id="@edition", text=header.strip() if meta["effective_quote"] else meta["edition_text"],
                         role="edition", version_quote=meta["edition_text"], effective_quote=meta["effective_quote"]))
    if physical_lines:
        for row in rows:
            row["physical_page"] = 1
    for number, line in remaining:
        location = {"physical_page": physical_lines[number-1]} if physical_lines else {}
        row = dict(context, section_id=f"абзац-{number}", text=line.strip(), **location)
        if markdown and (MARKDOWN_HEADING.match(line) or (structured is not None and not meta["role"])):
            row["role"] = "context"
        rows.append(row)
    if meta["title_scope"] and meta["role"] in {"general", "instruction"}:
        scope_id = "@title-scope"
        rows.append(dict(context, section_id=scope_id, text=meta["title_quote"], role="context",
                         **({"physical_page": 1} if physical_lines else {})))
        for item in (*rows, *body_rows):
            if item.get("role") not in {"context", "edition"}:
                item["condition"] = "; ".join(filter(None, (meta["title_scope"], item.get("condition"))))
                item["context_sections"] = (scope_id, *item.get("context_sections", ()))
    for item in body_rows:
        body = item["text"].strip()
        if item.get("clause_heading") and not meta["role"]:
            item["role"] = "context"
        if body:
            rows.append({**context, **item, "text": body})
        else:
            warnings.append(f"{path.name}, пункт {item['section_id']}: отсутствует текст.")
    if not rows:
        warnings.append(f"{path.name}: в документе отсутствует текст пунктов.")
    counts = Counter(row["section_id"] for row in rows)
    used = set(counts)
    for position, row in enumerate(rows, 1):
        if physical_lines:
            page = row["physical_page"]
            last = row.get("end_page", page)
            row["scope_quote"] = f"Page {page}" if page == last else f"Pages {page}–{last}"
        if counts[row["section_id"]] == 1:
            continue
        if physical_lines:
            prefix = f"page-{page}-b"
        elif markdown:
            prefix = "блок-"
        else:
            raise ValueError(f"{path.name}: номер пункта повторяется в одной редакции.")
        serial = 1 if physical_lines else position
        while f"{prefix}{serial}" in used:
            serial += 1
        row["section_id"] = f"{prefix}{serial}"
        used.add(row["section_id"])
    return dict(identity, effective_from=meta["effective_from"], effective_until=meta["effective_until"],
                amendment_base=meta["amendment_base"], removed=meta["removed"], retained=meta["retained"],
                amendment_uncertain=meta["amendment_uncertain"], sections=rows), warnings
