"""Read numbered clauses and printed page labels from EASA AD text copies."""
from datetime import datetime
import re


AD_NUMBER = r"\d{4}-\d{4}(?:R\d+)?"
HEADER = re.compile(r"(?im)^[ \t]*EASA AD No\.?\s*:[ \t]*(" + AD_NUMBER + r")[ \t]*$")
PAGE = re.compile(r"(?im)^[ \t]*(Page\s+(\d+)\s+of\s+(\d+))[ \t]*$")
POINT = re.compile(r"(?m)^[ \t]*\((\d+(?:\.\d+)*)\)[ \t]+(?=[A-Z])")
EFFECTIVE = re.compile(r"(?im)^\s*Effective Date:\s*(\d{1,2} [A-Za-z]+ \d{4})\s*$")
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


APPLICABILITY = re.compile(r"(?ims)^Applicability:[ \t]*\n(.*?)^Definitions:[ \t]*$")
MODELS = re.compile(r"ATR 72-\d{3}[A-Z]?(?:, ATR 72-\d{3}[A-Z]?)* and ATR 72-\d{3}[A-Z]? "
                    r"aeroplanes, all manufacturer serial numbers\.", re.I)
RECORDING = re.compile(
    r"When the AMP of an (?:aircraft|aeroplane) has been revised as required by paragraph \(\d+\) or \(\d+\) of this AD, "
    r"as applicable, that action ensures continued accomplishment of the tasks(?: and limitations)? as required by "
    r"paragraphs \(\d+\) and \(\d+\) of this AD for that (?:aircraft|aeroplane)\. Consequently, after revising the AMP, "
    r"as required by paragraph \(\d+\) or \(\d+\) of this AD, as applicable, it is not necessary that accomplishment of "
    r"individual action is recorded for demonstration of AD compliance on a continued basis\.", re.I)


def other_limits(pieces, number, credit):
    references = re.compile(r"\bparagraphs?\s+((?:\([\d.]+\)(?:\s*(?:,|and|or)\s*)?)+)", re.I)
    changes = re.compile(r"\b(?:notwithstanding|derogation|instead|except|in lieu|only|group|unless|does not apply|"
                         r"shall not apply|no later than|within \d+|deadline|extended|shortened)\b", re.I)
    ambiguous = []
    for key, parts in pieces.items():
        if key == number or parts is credit:
            continue
        body = compact(" ".join(row["text"] for row in parts)).partition("Ref. Publications:")[0].strip()
        if RECORDING.fullmatch(body):
            continue
        linked = any(f"({number})" in ref[1] for ref in references.finditer(body))
        if linked or (re.search(r"\bAMP\b", body) and changes.search(body)):
            ambiguous.extend(row["section_id"] for row in parts)
    return ambiguous


def easa_record(text, name):
    headers = list(HEADER.finditer(text))
    if not headers or text[:headers[0].start()].strip():
        return None
    ids = {m[1].upper() for m in headers}
    if len(ids) != 1:
        raise ValueError(f"{name}: в одном файле несколько номеров директив EASA.")
    doc_id = "EASA AD " + ids.pop()
    dates = set(EFFECTIVE.findall(text))
    effective = datetime.strptime(dates.pop(), "%d %B %Y").date().isoformat() if len(dates) == 1 else ""
    rows = []
    pieces = {}
    pages = []
    current = None
    boilerplate = []
    unclear_preamble = False
    applicability = []
    for i, header in enumerate(headers):
        page_text = text[header.end():headers[i+1].start() if i+1 < len(headers) else len(text)]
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
                    raise ValueError(f"{name}: номер пункта {number} повторяется.")
                current = number
                pieces[number] = []
            key = number or f"page-{page_id}"
            row = dict(section_id=key, text=content, scope_quote=label[1], role="easa_text")
            rows.append(row)
            if current is not None and content not in {"Credit:", "Recording AD Compliance:", "AMP Revision:"}:
                pieces[current].append(row)
            if field := APPLICABILITY.search(content):
                field_id = f"document-scope-page-{page_id}"
                applicability.append(field_id)
                scope = field[1].strip()
                if not MODELS.fullmatch(compact(scope)):
                    unclear_preamble = True
                rows.append(dict(section_id=field_id, text=field[0].split("Definitions:")[0].strip(),
                                 scope_quote=label[1], role="easa_context"))
            if previous := PREVIOUS_SOURCE.search(content):
                context_id = f"applicability-page-{page_id}"
                heading = "Required Action(s) and Compliance Time(s):"
                intro = content.rsplit(heading, 1)
                following = compact(content[previous.end():])
                known_intro = len(intro) == 2 and not intro[-1].split(previous[0], 1)[0].strip()
                if not known_intro or following not in {"", "Maintenance Tasks and Replacement of Life Limited Parts:"}:
                    unclear_preamble = True
                rows.append(dict(section_id=context_id, text=intro[-1].strip(), scope_quote=label[1], role="easa_context"))
                boilerplate.append(context_id)

    complete = bool(pages and pages == [(i+1, len(headers)) for i in range(len(headers))] and effective)
    if not complete:
        rows = [dict(section_id="unverified-document", text=text.strip(), role="easa_text")]
    else:
        def clause_text(parts):
            return re.sub(r"\s+(?:Credit|Recording AD Compliance):$", "", compact(" ".join(p["text"] for p in parts)))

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
