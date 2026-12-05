"""Read numbered clauses and printed page labels from EASA AD text copies."""
from datetime import datetime
import re
from .action_deadlines import parse_action_deadline


AD_NUMBER = r"\d{4}-\d{4}(?:R\d+)?"
HEADER = re.compile(r"(?im)^[ \t]*EASA AD No\.?\s*:[ \t]*(" + AD_NUMBER + r")[ \t]*$")
PAGE = re.compile(r"(?im)^[ \t]*(Page\s+(\d+)\s+of\s+(\d+))[ \t]*$")
POINT = re.compile(r"(?m)^[ \t]*\((\d+(?:\.\d+)*)\)[ \t]+(?=[A-Z])")
EFFECTIVE = re.compile(r"(?im)^[ \t]*Effective Date:\s*([^\s\r\n][^\r\n]*)")
DATE_VALUE = re.compile(r"(?:(?:Revision (\d+)): )?(\d{1,2} [A-Za-z]+ \d{4})(?: \(same as original issue\))?", re.I)
STAMP_LINE = re.compile(r"(?m)^[ \t]*SUPERSEDED[ \t]*(?=\r?$)")
PARAMETER = "duration:amp_revision_after_ad_effective_date"
CONDITION = "для применимой модели и конфигурации, при отсутствии ранее выполненного пересмотра AMP"
LIMIT = re.compile(
    r"Within (\d{1,4}) months? after the effective date of this AD, revise the approved AMP by incorporating "
    r"the limitations, tasks and associated thresholds and intervals described in the TLD, as applicable "
    r"to (?:aircraft|aeroplane) model and depending on (?:aircraft|aeroplane) configuration\.", re.I)
CREDIT_TRIGGER = re.compile(
    r"If, before the effective date of this AD, the AMP has been revised to incorporate the maintenance tasks "
    r"and life limitations as specified in (?:a previous TLD revision|ATR 72 TLD at Revision \d+), "
    r"that action ensures the continued accomplishment of those tasks and limitations\.", re.I)
TLD = r"as (?:defined in this AD|specified in the TLD), as applicable to (?:aircraft|aeroplane) model and depending on (?:aircraft|aeroplane) configuration"
CREDIT_RESULT = re.compile(
    r"Consequently, for an (?:aircraft|aeroplane) to which that AMP applies, it is acceptable to accomplish the "
    r"new and/or more restrictive tasks and limitations " + TLD + r", within the compliance times as specified in the TLD"
    r"(?: \(see note \d+ of this AD\))?, to comply with paragraph \(\d+\) of this AD\. For that AMP, it is acceptable "
    r"to incorporate the new and/or more restrictive tasks and limitations " + TLD +
    r", into the AMP to comply with paragraph \((\d+)\) of this AD\.", re.I)
PREVIOUS = re.compile(r"Required as indicated(?: by this AD, unless the actions required by this AD have been already "
                      r"accomplished|, unless accomplished previously):", re.I)
PREVIOUS_SOURCE = re.compile(PREVIOUS.pattern.replace(" ", r"\s+"), re.I)



def compact(text):
    return " ".join(text.split())


def directive_words(text):
    return compact(STAMP_LINE.sub("", text))


APPLICABILITY = re.compile(r"(?ims)^Applicability:[ \t]*\n(.*?)^Definitions:[ \t]*$")
MODELS = re.compile(r"ATR 72-\d{3}[A-Z]?(?:, ATR 72-\d{3}[A-Z]?)* and ATR 72-\d{3}[A-Z]? "
                    r"aeroplanes, all manufacturer serial numbers\.", re.I)
RECORDING = re.compile(
    r"When the AMP of an (?:aircraft|aeroplane) has been revised as required by paragraph \(\d+\) or \(\d+\) of this AD, "
    r"as applicable, that action ensures continued accomplishment of the tasks(?: and limitations)? as required by "
    r"paragraphs \(\d+\) and \(\d+\) of this AD for that (?:aircraft|aeroplane)\. Consequently, after revising the AMP, "
    r"as required by paragraph \(\d+\) or \(\d+\) of this AD, as applicable, it is not necessary that accomplishment of "
    r"individual action is recorded for demonstration of AD compliance on a continued basis\.", re.I)

ACTION_PREAMBLE = re.compile(
    r"Required Action\(s\) and Compliance Time\(s\):\s*"
    r"(?P<condition>Required as indicated by this AD, unless the action(?:\(s\)|s)? required by this AD "
    r"ha(?:s|ve) been already\s+accomplished:)\s*(?P<heading>[A-Za-z -]+):\s*$", re.I)
METHOD = re.compile(r"[^.;:]+,? is an acceptable (?:alternative )?method to comply with "
                    r"(?:the requirements of )?paragraph \((\d+)\) of this AD(?: for that aeroplane)?\.", re.I)


def mark_action_deadlines(pieces, rows, applicability):
    """Keep the text of the primary method separate from the scope and alternatives."""
    preambles = [(r, m) for r in rows if r["section_id"].startswith("page-")
                 if (m := ACTION_PREAMBLE.search(r["text"]))]
    preamble_id = None
    for number, parts in pieces.items():
        if len(parts) != 1:
            continue
        deadline = parse_action_deadline(directive_words(parts[0]["text"]))
        if deadline is None:
            continue
        row = parts[0]
        context = list(applicability)
        clear = len(applicability) == 1 and len(preambles) == 1
        if len(preambles) == 1:
            page, match = preambles[0]
            clear = (clear and rows.index(page) < rows.index(row)
                     and not re.search(r"\b(for|group|except|unless|only|if|without|with|before|after)\b", match["heading"], re.I))
            if preamble_id is None:
                preamble_id = "action-condition-" + page["section_id"]
                rows.append(dict(section_id=preamble_id, text=page["text"][match.start("condition"):].strip(),
                                 scope_quote=page["scope_quote"], role="easa_context"))
            context.append(preamble_id)
        for other, fragments in pieces.items():
            if other == number:
                continue
            text = directive_words("\n".join(part["text"] for part in fragments)).partition("Ref. Publications:")[0].strip()
            independent = parse_action_deadline(text)
            if independent and independent.action != deadline.action:
                continue
            alternative = METHOD.fullmatch(text)
            if alternative and alternative[1] == number and not re.search(
                    r"\b(within|until|except|unless|no later|deadline|instead of|months?|days?)\b", text, re.I):
                for part in fragments:
                    if part["text"].partition("Ref. Publications:")[0].strip():
                        part["role"] = "easa_alternative"
                        context.append(part["section_id"])
                    if "Ref. Publications:" in part["text"]:
                        break
            else:
                # Another unparsed operative clause may qualify this deadline.
                clear = False
                context.append(other)
        row["role"] = "easa_action_limit" if clear else "easa_uncertain_action_limit"
        row["context_sections"] = context


def other_limits(pieces, number, credit):
    references = re.compile(r"\bparagraphs?\s+((?:\([\d.]+\)(?:\s*(?:,|and|or)\s*)?)+)", re.I)
    changes = re.compile(r"\b(?:notwithstanding|derogation|instead|except|in lieu|only|group|unless|does not apply|"
                         r"shall not apply|no later than|within \d+|deadline|extended|shortened)\b", re.I)
    ambiguous = []
    for key, parts in pieces.items():
        if key == number or parts is credit:
            continue
        body = directive_words("\n".join(row["text"] for row in parts)).partition("Ref. Publications:")[0].strip()
        if RECORDING.fullmatch(body):
            continue
        linked = any(f"({number})" in ref[1] for ref in references.finditer(body))
        if linked or (re.search(r"\bAMP\b", body) and changes.search(body)):
            ambiguous.extend(row["section_id"] for row in parts)
    return ambiguous


def edition_date(text, number):
    fields = EFFECTIVE.findall(text)
    if len(fields) != 1:
        return ""
    match = DATE_VALUE.fullmatch(compact(fields[0]))
    if not match:
        return ""
    revision, day = match.groups()
    current_revision = number.partition("R")[2]
    if revision and revision != current_revision:
        return ""
    if current_revision:
        history = re.findall(r"(?im)^[ \t]*Revision " + current_revision + r":[ \t]*(.*)$", text)
        for line in history:
            historical = DATE_VALUE.fullmatch(compact(line))
            if not historical or historical[1] or historical[2].casefold() != day.casefold():
                return ""
    try:
        return datetime.strptime(day, "%d %B %Y").date().isoformat()
    except ValueError:
        return ""


def physical_layout(pages, number):
    appendix = None
    for index, text in enumerate(pages, 1):
        headers = list(HEADER.finditer(text))
        if len(headers) != 1 or headers[0][1].upper() != number or directive_words(text[:headers[0].start()]):
            return None, f"Страница {index}: не подтверждён заголовок той же директивы."
        labels = list(PAGE.finditer(text))
        if labels:
            if len(labels) != 1 or (int(labels[0][2]), int(labels[0][3])) != (index, len(pages)) or appendix:
                return None, f"Страница {index}: печатная нумерация расходится с порядком страниц PDF."
        elif appendix is None:
            if index == 1 or not re.search(r"(?im)^[ \t]*Appendix[ \t]*$", text):
                return None, f"Страница {index}: нет печатного номера или подтверждённого начала приложения."
            appendix = index
    return appendix, ""


def easa_record(text, name, physical_pages=None):
    headers = list(HEADER.finditer(text))
    if not headers or directive_words(text[:headers[0].start()]):
        return None
    ids = {m[1].upper() for m in headers}
    if len(ids) != 1:
        raise ValueError(f"{name}: в одном файле несколько номеров директив EASA.")
    number_id = ids.pop()
    doc_id = "EASA AD " + number_id
    effective = edition_date(text, number_id)
    appendix, problem = physical_layout(physical_pages, number_id) if physical_pages is not None else (None, "")
    if not effective:
        problem = "Не подтверждена дата вступления в силу указанной редакции директивы."

    rows = []
    pieces = {}
    repeated = set()
    pages = []
    current = None
    boilerplate = []
    unclear_preamble = False
    applicability = []
    for i, header in enumerate(headers):
        page_text = text[header.end():headers[i+1].start() if i+1 < len(headers) else len(text)]
        if problem:
            break
        if appendix is not None and i + 1 >= appendix:
            rows.append(dict(section_id=f"page-{i+1}", text=page_text.strip(), physical_page=i+1,
                             scope_quote="", role="easa_partial",
                             read_issue="Приложение. Строки таблицы требуют сверки с оригиналом."))
            continue
        label = PAGE.search(page_text)
        if not label:
            break
        page_id, total = int(label[2]), int(label[3])
        pages.append((page_id, total))
        body = page_text[label.end():].strip()
        body = re.sub(r"(?:^|\n)\s*SUPERSEDED\s*$", "", body).strip()
        markers = list(POINT.finditer(body))
        fragments = [(None, body[:markers[0].start()] if markers else body)]
        fragments.extend((m[1], body[m.end():markers[j+1].start() if j+1 < len(markers) else len(body)])
                         for j, m in enumerate(markers))
        for number, content in fragments:
            content = content.strip()
            if not content:
                continue
            if number is not None:
                if number in pieces:
                    if physical_pages is None:
                        raise ValueError(f"{name}: номер пункта {number} повторяется.")
                    repeated.add(number)
                current = number
                pieces.setdefault(number, [])
            key = number or f"page-{page_id}"
            row = dict(section_id=key, text=content, scope_quote=label[1], role="easa_text")
            if physical_pages is not None:
                row["physical_page"] = page_id
            rows.append(row)
            if current is not None and content not in {"Credit:", "Recording AD Compliance:", "AMP Revision:"}:
                pieces[current].append(row)
            if field := APPLICABILITY.search(content):
                field_id = f"document-scope-page-{page_id}"
                applicability.append(field_id)
                scope = field[1].strip()
                if not MODELS.fullmatch(directive_words(scope)):
                    unclear_preamble = True
                rows.append(dict(section_id=field_id, text=field[0].split("Definitions:")[0].strip(),
                                 scope_quote=label[1], role="easa_context"))
            structure = STAMP_LINE.sub(lambda m: " " * len(m[0]), content)
            if previous := PREVIOUS_SOURCE.search(structure):
                context_id = f"applicability-page-{page_id}"
                heading = "Required Action(s) and Compliance Time(s):"
                intro = content.rsplit(heading, 1)
                following = directive_words(content[previous.end():])
                known_intro = len(intro) == 2 and not directive_words(content[content.rfind(heading) + len(heading):previous.start()])
                if not known_intro or following not in {"", "Maintenance Tasks and Replacement of Life Limited Parts:"}:
                    unclear_preamble = True
                rows.append(dict(section_id=context_id, text=intro[-1].strip(), scope_quote=label[1], role="easa_context"))
                boilerplate.append(context_id)

    expected = appendix - 1 if appendix else len(headers)
    if not problem and pages != [(i+1, len(headers)) for i in range(expected)]:
        problem = "Не подтверждена последовательность печатных страниц директивы."
    if problem:
        rows = [dict(section_id="unverified-document", text=text.strip(), role="easa_partial", read_issue=problem)]
    elif appendix or repeated:
        used = {row["section_id"] for row in rows}
        for row in rows:
            if row["section_id"] in repeated:
                prefix = f"page-{row['physical_page']}-p{row['section_id']}"
                locator = prefix
                serial = 1
                while locator in used:
                    serial += 1
                    locator = f"{prefix}-b{serial}"
                row["section_id"] = locator
                used.add(locator)
            if row["role"] == "easa_text":
                row["role"] = "easa_partial"
                if repeated:
                    row["read_issue"] = "В директиве повторяется печатный номер пункта. Уточните ссылку по странице."
    else:
        mark_action_deadlines(pieces, rows, applicability)
        def clause_text(parts):
            return re.sub(r"\s+(?:Credit|Recording AD Compliance):$", "", directive_words("\n".join(p["text"] for p in parts)))

        credits = {}
        for parts in pieces.values():
            wording = clause_text(parts)
            trigger = CREDIT_TRIGGER.match(wording)
            result = CREDIT_RESULT.fullmatch(wording[trigger.end():].strip()) if trigger else None
            if result:
                credits.setdefault(result[1], []).append(parts)
        for number, parts in pieces.items():
            if len(parts) != 1:
                continue
            wording = clause_text(parts)
            limit = LIMIT.fullmatch(wording)
            if not limit:
                continue
            row = parts[0]
            context = credits.get(number, [])
            if len(context) == 1 and len(boilerplate) == 1:
                additional = other_limits(pieces, number, context[0])
                row["role"] = "easa_unresolved_limit" if additional or unclear_preamble or len(applicability) != 1 else "easa_limit"
                for part in context[0]:
                    part["role"] = "easa_context"
                row["context_sections"] = [*applicability, *boilerplate, *(r["section_id"] for r in context[0]), *additional]
    for row in rows:
        row.update(doc_id=doc_id, version=effective or "не указана", source_file=name, object_id=doc_id,
                   variant="", priority=0, basis="", heading=doc_id, metadata_quotes=[headers[0][0].strip()])
    supersedes = re.search(r"(?im)^\s*Supersedure:\s*This AD supersedes EASA AD (" + AD_NUMBER + r")\b", text)
    return dict(doc_id=doc_id, version=effective or "не указана", effective_from=effective,
                supersedes="EASA AD " + supersedes[1].upper() if supersedes else "", sections=rows)
