"""Read a physical PDF page from its text layer or a locally rendered image."""

import csv
import io
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from pypdf import PdfReader, Transformation
from pypdf.errors import PyPdfError
from pypdf.generic import ContentStream


@dataclass(frozen=True)
class PageReading:
    text: str
    method: str
    issue: str = ""


DAMAGED_GLYPHS = re.compile(r"[\ufffd\x00-\x08\x0e-\x1f\ue000-\uf8ff]|\(cid:\d+\)")


def raster_placements(stream, resources, parent, pdf, ancestors):
    if stream is None:
        return
    objects = resources.get("/XObject", {}) if resources else {}
    objects = objects.get_object() if objects else {}
    current = parent
    stack = []
    for args, op in stream.operations:
        if op == b"q":
            stack.append(current)
        elif op == b"Q" and stack:
            current = stack.pop()
        elif op == b"cm":
            current = Transformation(tuple(map(float, args))).transform(current)
        elif op == b"INLINE IMAGE":
            yield current.ctm
        elif op == b"Do" and args and args[0] in objects:
            obj = objects[args[0]].get_object()
            if obj.get("/Subtype") == "/Image":
                yield current.ctm
            elif obj.get("/Subtype") == "/Form":
                if id(obj) in ancestors or len(ancestors) >= 24:
                    # Fall back to the physical rendering for cyclic/deep form trees.
                    yield None
                    continue
                transform = Transformation(tuple(map(float, obj.get("/Matrix", (1, 0, 0, 1, 0, 0)))))
                nested = obj.get("/Resources")
                yield from raster_placements(ContentStream(obj, pdf), nested.get_object() if nested else resources,
                                             transform.transform(current), pdf, ancestors | {id(obj)})


def native_layer(page):
    # A full-page scan may have several paragraphs of selectable letterhead.
    # Inspect the placement of native text over the bitmap, including rotations.
    if tuple(page.cropbox) != tuple(page.mediabox):
        # The text layer may contain content intentionally outside the visible page.
        # Only the cropped rendering is suitable as evidence, including on failure.
        return "", True
    native_origins = []
    def text_position(text, cm, tm, font, size):
        if any(c.isalnum() for c in text):
            x, y = tm[4:6]
            native_origins.append((x * cm[0] + y * cm[2] + cm[4], x * cm[1] + y * cm[3] + cm[5]))

    text = page.extract_text(visitor_text=text_position) or ""
    if not body_text(text):
        return text, True
    area = float(page.cropbox.width * page.cropbox.height)
    resources = page.get_inherited("/Resources")
    for draw in raster_placements(page.get_contents(), resources, Transformation(), page.pdf, set()):
        if draw is None:
            return text, True
        a, b, c, d, x, y = draw
        determinant = a*d - b*c
        if not determinant or abs(determinant) < .22 * area:
            continue
        bands = set()
        for tx, ty in native_origins:
            # Convert the origin into the image's unit square.
            u = (d*(tx-x) - c*(ty-y)) / determinant
            v = (a*(ty-y) - b*(tx-x)) / determinant
            if 0 <= u <= 1 and 0 <= v <= 1:
                bands.add(min(7, int(v*8)))
        if len(bands) < 4:
            return text, True
    return text, False


def body_text(text):
    return re.sub(r"Документ зарегистрирован[^\n]*|Страница создана:[^\n]*|Страница\s+\d+\s+из\s+\d+\.?", "", text, flags=re.I).strip()


def recognize_page(path, number, timeout, longest_side):
    with TemporaryDirectory(prefix="lumo-ocr-") as directory:
        prefix = Path(directory) / "page"
        until = monotonic() + timeout
        subprocess.run(["pdftoppm", "-cropbox", "-f", str(number), "-l", str(number), "-singlefile", "-scale-to", str(longest_side),
                        "-gray", "-png", str(path.resolve()), str(prefix)],
                       check=True, timeout=timeout, stdin=subprocess.DEVNULL, capture_output=True)
        result = subprocess.run(["tesseract", str(prefix.with_suffix(".png")), "stdout", "-l", "rus+eng", "--psm", "1", "tsv"],
                                env={**os.environ, "OMP_THREAD_LIMIT": "1"}, stdin=subprocess.DEVNULL,
                                check=True, timeout=max(.1, until - monotonic()), capture_output=True)
    lines = {}
    scores = []
    uncertain_number = False
    for word in csv.DictReader(io.StringIO(result.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE):
        token = (word.get("text") or "").strip()
        if word["level"] != "5" or not token:
            continue
        key = (word["block_num"], word["par_num"], word["line_num"])
        lines.setdefault(key, []).append(token)
        score = float(word["conf"])
        if any(c.isalnum() for c in token):
            scores.append(score)
            if any(c.isdigit() for c in token) and score < 65:
                uncertain_number = True
    text = "\n".join(" ".join(line) for line in lines.values())
    if not scores:
        return PageReading("", "ocr", "На странице не удалось распознать текст.")
    issue = ""
    if sum(scores) / len(scores) < 75 or uncertain_number:
        issue = "Распознавание неуверенное. Сверьте текст и числа с изображением страницы."
    return PageReading(text, "ocr", issue)


def read_page(path, page, number):
    try:
        text, scan = native_layer(page)
        if body_text(text) and not DAMAGED_GLYPHS.search(text) and not scan:
            return PageReading(text, "text")
    except (PyPdfError, ValueError, KeyError, TypeError, RecursionError):
        text, scan = "", True
    # A second native decoder can recover a font mapping before rasterization.
    if text and DAMAGED_GLYPHS.search(text):
        try:
            native = subprocess.run(["pdftotext", "-f", str(number), "-l", str(number), "-enc", "UTF-8",
                                     "-layout", str(path.resolve()), "-"], check=True, capture_output=True, timeout=8)
            recovered = native.stdout.decode("utf-8").strip("\f")
            if body_text(recovered) and not DAMAGED_GLYPHS.search(recovered) and not scan:
                return PageReading(recovered, "text")
        except (OSError, UnicodeError, subprocess.SubprocessError):
            pass
    try:
        # Aim for 200 dpi on large-format drawings. Bound the rendered image
        # while keeping small print legible on pages larger than A4.
        points = max(float(page.cropbox.width), float(page.cropbox.height)) * float(page.user_unit)
        longest_side = int(min(5200, max(2400, points * 200 / 72)))
        result = recognize_page(path, number, 35, longest_side)
    except FileNotFoundError:
        return PageReading(text, "partial", "Распознавание сканов недоступно.")
    except (subprocess.SubprocessError, OSError, UnicodeError, ValueError, KeyError):
        return PageReading(text, "partial", "Не удалось распознать изображение страницы.")
    if not body_text(result.text):
        return PageReading(text or result.text, "partial", result.issue or "Распознан только штамп страницы.")
    return result


def read_pages(path, number=None):
    try:
        with path.open("rb") as stream:
            reader = PdfReader(stream)
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValueError(f"{path.name}: для чтения PDF требуется пароль.")
            pages = reader.pages
            if number is not None:
                if not 1 <= number <= len(pages):
                    raise ValueError("Такой страницы в исходном PDF нет.")
                return [read_page(path, pages[number - 1], number)]
            return [read_page(path, page, i) for i, page in enumerate(pages, 1)]
    except (PyPdfError, KeyError) as error:
        raise ValueError(f"{path.name}: не удалось прочитать PDF.") from error
