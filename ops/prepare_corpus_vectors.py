"""Compute reusable section embeddings from the verified original files in a sites export."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.document_input import document_record
from service.domain import filename
from service.hybrid import passage_key, passage_text, passage_vector
from ops.corpus_replica import original_key


def prepare(snapshot, destination):
    manifest = json.loads((snapshot / "manifest.json").read_bytes())
    fragments = (snapshot / "fragments.ndjson").read_bytes()
    if sha256(fragments).hexdigest() != manifest["sha256"]:
        raise ValueError("Invalid snapshot checksum")
    originals = {}
    for line in fragments.splitlines():
        _, row = json.loads(line)
        key = original_key(row, manifest["bucket"])
        originals[(filename(row["source_filename"]), key)] = row["artifact_sha"]
    vectors = {}
    with TemporaryDirectory() as work:
        for (name, key), digest in originals.items():
            contents = (snapshot / key).read_bytes()
            if sha256(contents).hexdigest() != digest:
                raise ValueError("Invalid original checksum")
            path = Path(work) / name
            path.write_bytes(contents)
            record, _ = document_record(path)
            for section in record["sections"]:
                text = passage_text(section)
                vectors[passage_key(text)] = passage_vector(text, "bge-m3")
    destination.write_text(json.dumps(vectors, separators=(",", ":"), allow_nan=False))
    print(len(vectors), "section embeddings")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("destination", type=Path)
    args = cli.parse_args()
    prepare(args.snapshot, args.destination)
