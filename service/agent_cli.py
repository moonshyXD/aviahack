import json
import logging
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from collections import OrderedDict
from threading import Lock

from agent.document_input import document_record

from .domain import Analysis, Invalid, Unavailable


class LocalAgent:
    def __init__(self, project: Path):
        self.project = project
        self._cache = OrderedDict()
        self._lock = Lock()

    @staticmethod
    def _key(files, day):
        return str(day), tuple(sorted((f.name, f.digest) for f in files))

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

    def analyze(self, files, day, previous, old_day):
        with TemporaryDirectory(prefix="trout-") as directory:
            current = self._folder(Path(directory) / "current", files)
            new_input = current if len(files) > 1 else current / files[0].name
            destination = Path(directory) / "new-analysis.json"
            args = [new_input, day, destination]
            if previous:
                prior = Path(directory) / "previous-analysis.json"
                with self._lock:
                    cached = self._cache.get(self._key(previous, old_day))
                old_input = Path(directory) / "previous"
                if cached:
                    prior.write_bytes(cached)
                else:
                    old = self._folder(old_input, previous)
                    old_input = old if len(previous) > 1 else old / previous[0].name
                args.extend((old_input, old_day, prior))
            report = self._invoke(args)
            if destination.stat().st_size <= 4 * 1024 * 1024:
                cached = destination.read_bytes()
                key = self._key(files, day)
                with self._lock:
                    self._cache[key] = cached
                    self._cache.move_to_end(key)
                    if len(self._cache) > 8:
                        self._cache.popitem(last=False)

            materials, versions = [], {}
            for file in files:
                try:
                    record, _ = document_record(current / file.name)
                except (ValueError, OSError):
                    versions[file.name] = (None, None)
                    report.setdefault("warnings", []).append(
                        f"{file.name}: исходный файл сохранён, его пункты недоступны для поиска.")
                    continue
                versions[file.name] = (record["doc_id"], record["version"])
                for section in record["sections"]:
                    materials.append({key: section[key] for key in
                                      ("doc_id", "version", "section_id", "source_file", "text")})
            return Analysis(report, materials, versions)
