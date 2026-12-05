"""Map CommonMark source blocks to numbered clauses and separately citable headings."""

from collections import Counter
import re
from typing import NamedTuple

from markdown_it import MarkdownIt


_NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)(?:[.)](?=\s|$)|(?=\s|$))\s*")
_QUALIFIER = re.compile(r"(?:^|[\s(,])((?:кроме|за исключением|при|если|только|для|в условиях|в период)\s+.+)$", re.I)
_EXAMPLE = re.compile(r"^(?:пример(?:ы)?|образец|example|sample)\b", re.I)


class MarkdownBlocks(NamedTuple):
    preamble: str
    sections: list[dict] | None
    ignored_lines: set[int]


def markdown_blocks(text: str) -> MarkdownBlocks:
    lines = text.splitlines(keepends=True)
    tokens = MarkdownIt("commonmark").parse(text)
    # Quoted material, examples and comments are not the author's assertions.
    ignored = set()
    for token in tokens:
        if token.map and token.type in {"fence", "code_block", "blockquote_open", "html_block"}:
            start, end = token.map
            ignored.update(range(start, end))

    sections = []
    stack = []
    offset = None
    ids = Counter()
    seen_title = False
    for i, token in enumerate(tokens):
        if not token.map:
            continue
        start, end = token.map
        if start in ignored:
            continue
        raw = "".join(lines[start:end]).strip()
        if not raw:
            continue
        if token.type == "heading_open" and token.level == 0:
            level = int(token.tag[1:])
            if level == 1 and offset is None and not seen_title:
                seen_title = True
                continue
            offset = start if offset is None else offset
            while stack and stack[-1][0] >= level:
                stack.pop()
            title = tokens[i + 1].content.strip()
            number = _NUMBERED.match(title)
            label = title[number.end():] if number else title
            context_id = f"заголовок-{start + 1}"
            stack.append((level, number[1] if number else "", label, context_id))
            sections.append(dict(section_id=context_id, text=raw, role="context"))
        elif token.type == "paragraph_open" and stack:
            _, number, label, context_id = stack[-1]
            first = re.match(r"^(\d+(?:\.\d+)*)(?:[.)])\s+", raw)
            if first:
                raw = raw[first.end():].strip()
            if not raw:
                continue
            section_id = first[1] if first else number or f"абзац-{start + 1}"
            ids[section_id] += 1
            if ids[section_id] > 1:
                section_id += f"@{start + 1}"
            # All parent scopes qualify this clause, including unrestricted-looking
            # names of fleets, seasons or operating modes.
            conditions = [s[2] for s in stack[:-1]]
            if qualifier := _QUALIFIER.search(label):
                conditions.append(qualifier[1].rstrip(")"))
            row = dict(section_id=section_id, text=raw, clause_heading=label,
                       condition="; ".join(conditions),
                       context_sections=tuple(s[3] for s in stack))
            if any(_EXAMPLE.match(s[2]) for s in stack):
                row["role"] = "context"
            sections.append(row)
    by_heading = {}
    for row in sections:
        if "clause_heading" in row:
            by_heading.setdefault(row["context_sections"][-1], []).append(row)
    qualifiers_by_heading = {}
    for heading_id, siblings in by_heading.items():
        qualifiers_by_heading[heading_id] = [row for row in siblings if re.match(
            r"^(?:кроме|за исключением|при условии|если|только|исключение|"
            r"(?:это|данное|настоящее) требование|(?:не )?распространяется|применяется)\b", row["text"], re.I)]
    for siblings in by_heading.values():
        for row in siblings:
            qualifiers = [q for parent in row["context_sections"] for q in qualifiers_by_heading.get(parent, ())]
            if row in qualifiers:
                row["role"] = "context"
            elif qualifiers:
                row["context_sections"] += tuple(q["section_id"] for q in qualifiers)
                row["condition"] = "; ".join(filter(None, (row["condition"], *(q["text"] for q in qualifiers))))
    if offset is None:
        return MarkdownBlocks(text, None, ignored)
    return MarkdownBlocks("".join(lines[:offset]), sections, ignored)
