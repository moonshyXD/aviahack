"""Export a saved CLI transcript, including a pinned corpus-analyze publication."""
import argparse
import json
from pathlib import Path

from .reports import MEDIA_TYPES, render_report


def source_files(report, manifest):
    if not report.get("snapshot") or report["snapshot"] != manifest.get("snapshot"):
        raise ValueError("Манифест и отчёт относятся к разным снимкам.")
    catalog = {}
    for page in manifest["fragments"]:
        key = (page["doc_id"], page["edition_key"], page["source_filename"])
        provenance = dict(name=key[2], doc_id=key[0], version=key[1], sha256=page["artifact_sha"],
                          source_url=page["source_url"], observed_at=page["observed_at"])
        if key in catalog and catalog[key] != provenance:
            raise ValueError("В манифесте неоднозначный источник документа: " + key[2])
        catalog[key] = provenance
    for page in manifest["fragments"]:
        key = (page["doc_id"], page["edition_key"], page["source_filename"])
        number = page.get("address", {}).get("page")
        if type(number) is int and number > 0:
            catalog[key].setdefault("pages", {})[page["id"]] = number
    result = []
    for doc in report["documents"]:
        key = (doc["doc_id"], doc["version"], doc["source_file"])
        if key not in catalog:
            raise ValueError("В манифесте нет источника документа: " + key[2])
        result.append(catalog[key])
    return result


def main():
    parser = argparse.ArgumentParser(description="Скачать DOCX, HTML и JSON для сохранённого результата CLI.")
    parser.add_argument("transcript", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--manifest", type=Path, help="Ответ open_snapshot для того же снимка MCP.")
    args = parser.parse_args()
    try:
        report = json.loads(args.transcript.read_text(encoding="utf-8"))
        if not isinstance(report.get("findings"), list) or not isinstance(report.get("documents"), list):
            raise ValueError("Ожидается результат analyze или corpus-analyze.")
        files = source_files(report, json.loads(args.manifest.read_text(encoding="utf-8"))) if args.manifest else []
        saved = dict(schema_version=1, analysis_date=report["context"]["analysis_date"], files=files, report=report)
        rendered = {fmt: render_report(saved, fmt) for fmt in MEDIA_TYPES}
        args.directory.mkdir(parents=True, exist_ok=True)
        for fmt, content in rendered.items():
            (args.directory / ("report." + fmt)).write_bytes(content)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Ошибка выгрузки: {error}\n")


if __name__ == "__main__":
    main()
