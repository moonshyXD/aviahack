"""Publish an isolated vector-enabled copy of the exact physical corpus index for the benchmark."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import requests

from corpus_mcp.catalog import Publications
from corpus_mcp.models import FIELDS, with_vectors
from corpus_mcp.repository import EvidenceRepository
from ingestion.search import CorpusSearch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--writer", default="http://127.0.0.1:19200")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-manifest", type=Path, help="Rebuild an archived publication using exact PostgreSQL evidence.")
    args = parser.parse_args()
    if args.source_manifest:
        archived = json.loads(args.source_manifest.read_text())
        generation, records = archived["publication"], archived["fragments"]
    else:
        published = Publications(args.writer, "aviation-corpus-fragments", None)
        snapshot = published.open()
        generation, records = snapshot["snapshot"], snapshot["fragments"]

    def materials():
        repository = EvidenceRepository()
        try:
            for record in records:
                row = dict(record)
                text = repository.read(row)
                if sha256(text.encode()).hexdigest() != row.pop("text_sha256"):
                    raise ValueError(f"Evidence changed: {row['id']}")
                yield dict(row, text=text)
        finally:
            repository.conn.close()

    target = CorpusSearch(args.writer, "aviation-corpus-benchmark")
    count = target.publish(with_vectors(materials(), FIELDS), FIELDS)
    alias = requests.get(args.writer + "/_alias/" + target.alias, timeout=10)
    alias.raise_for_status()
    benchmark, = alias.json()
    manifest = {"publication": generation, "benchmark": benchmark, "count": count, "fragments": records}
    args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(count, benchmark, sha256(args.output.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
