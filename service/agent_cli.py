import json
import logging
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from collections import OrderedDict
from threading import Lock

from agent.document_input import document_record, read_text
from agent.model_extraction import extractor_version

from .domain import Analysis, Invalid, Unavailable


class LocalAgent:
    def version_for(self, mode):
        return extractor_version(mode)

    def __init__(self, project: Path):
        self.project = project
        self._cache = OrderedDict()
        self._lock = Lock()

    def excerpt(self, source, page=None):
        """Return a bounded reading from the verified original for the chat."""
        from agent.pdf_reader import read_pages
        is_pdf = source.name.lower().endswith(".pdf")
        if page is not None and (not is_pdf or page < 1):
            raise Invalid("Номер страницы должен быть положительным и применим только к PDF.")
        metadata = {}
        try:
            with TemporaryDirectory() as folder:
                path = Path(folder) / source.name
                path.write_bytes(source.data)
                if is_pdf:
                    page = page or 1
                    reading, = read_pages(path, page)
                    text = reading.text
                    metadata = dict(method=reading.method, issue=reading.issue)
                else:
                    text, _ = read_text(path)
        except (ValueError, KeyError) as error:
            raise Invalid(str(error)) from error
        return dict(text=text[:16000], truncated=len(text) > 16000, page=page, sha256=source.digest, **metadata)

    @staticmethod
    def _key(files, day, version):
        return version, str(day), tuple(sorted((f.name, f.digest) for f in files))

    def _folder(self, root, files):
        root.mkdir()
        for source in files:
            (root / source.name).write_bytes(source.data)
        return root

    def _invoke(self, args):
        try:
            proc = subprocess.run([sys.executable, "-m", "service.analyze_worker", *map(str, args)],
                                  cwd=self.project, capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired as error:
            raise Unavailable("Агент не завершил анализ за 90 секунд.") from error
        if proc.returncode == 2 and proc.stderr.startswith("Ошибка:"):
            raise Invalid(proc.stderr.strip().splitlines()[-1][:600])
        if proc.returncode != 0:
            logging.error("Agent exited %s: %s", proc.returncode, proc.stderr[-2500:])
            raise Unavailable("Агент не завершил проверку. Результат не опубликован.")
        output = json.loads(proc.stdout)
        if not isinstance(output.get("findings"), list):
            raise Unavailable("В ответе агента отсутствует список проверенных инструкций.")
        return output

    def _materials(self, current, files):
        warnings = []
        materials, versions, records, read_warnings = [], {}, {}, []
        for file in files:
            try:
                record, notes = document_record(current / file.name)
                records[file.name] = record
                read_warnings.extend(notes)
            except (ValueError, OSError) as error:
                if len(files) == 1 and file.name.lower().endswith(".pdf"):
                    raise Invalid(str(error)) from error
                read_warnings.append(f"Пропущен файл {file.name}. {error}")
                versions[file.name] = (None, None)
                warnings.append(
                    f"{file.name}: исходный файл сохранён, его пункты недоступны для поиска.")
                continue
            versions[file.name] = (record["doc_id"], record["version"])
            for section in record["sections"]:
                materials.append({key: section[key] for key in
                                  ("doc_id", "version", "section_id", "source_file", "text")})
        return materials, versions, warnings, records, read_warnings

    def _original_context(self, records, report):
        """For unresolved findings retain neighbouring original sections as review evidence."""
        for finding in report["findings"]:
            if finding["verdict"] != "needs_expert":
                continue
            context = []
            seen = set()
            for item in finding["evidence"]:
                name = item["source_file"]
                sections = records[name]["sections"]
                for pos, row in enumerate(sections):
                    if row["section_id"] != item["section_id"]:
                        continue
                    for neighbour in sections[max(0, pos - 1):pos + 2]:
                        locator = neighbour["section_id"]
                        if (name, locator) in seen or locator == item["section_id"]:
                            continue
                        seen.add((name, locator))
                        context.append({key: neighbour[key] for key in
                                        ("source_file", "doc_id", "version", "section_id", "text")})
                    break
            if context:
                finding["original_context"] = context

    def analyze(self, files, day, previous, old_day, *, mode="deepseek", search_key=None, index=None, uploads=(), prior_state=None, snapshots=None, preview=False, search_scope=None):
        with TemporaryDirectory(prefix="trout-") as directory:
            current = self._folder(Path(directory) / "current", files)
            new_input = current if len(files) > 1 else current / files[0].name
            destination = Path(directory) / "new-analysis.json"
            materials, versions, warnings, records, read_warnings = self._materials(current, files)
            args = [new_input, day, destination, "--mode", mode]
            if any(file.name.lower().endswith(".pdf") for file in files):
                prepared = Path(directory) / "parsed.json"
                prepared.write_text(json.dumps({"records": [records[k] for k in sorted(records)], "warnings": read_warnings},
                                               ensure_ascii=False), encoding="utf-8")
                args.extend(["--records", prepared])
            version = self.version_for(mode)
            if search_key is not None:
                from .hybrid import prepare
                retrieval = prepare(index, search_key, materials, set(uploads), snapshots, preview, search_scope)
                retrieval["uploads"] = list(uploads)
                retrieval["collections"] = sorted({item["collection"] for item in materials})
                config = Path(directory) / "search.json"
                config.write_text(json.dumps(dict(endpoint=index.endpoint, retrieval=retrieval)), encoding="utf-8")
                args.extend(["--search", config])
            if previous:
                prior = Path(directory) / "previous-analysis.json"
                with self._lock:
                    cached = prior_state if search_key is not None else self._cache.get(self._key(previous, old_day, version))
                old_input = Path(directory) / "previous"
                if cached:
                    prior.write_bytes(cached)
                else:
                    old = self._folder(old_input, previous)
                    old_input = old if len(previous) > 1 else old / previous[0].name
                args.extend((old_input, old_day, prior))
            report = self._invoke(args)
            if search_key is None and destination.stat().st_size <= 4 * 1024 * 1024:
                cached = destination.read_bytes()
                key = self._key(files, day, version)
                with self._lock:
                    self._cache[key] = cached
                    self._cache.move_to_end(key)
                    if len(self._cache) > 8:
                        self._cache.popitem(last=False)

            if search_key is not None:
                self._original_context(records, report)
            report["warnings"].extend(warnings)
            return Analysis(report, materials, versions, destination.read_bytes() if search_key is not None else None)
