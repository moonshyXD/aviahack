"""Read verified original pages for the EN acceptance run using the sites MCP environment."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from agent.mcp_corpus import CorpusClient


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    pages = []
    with CorpusClient() as client:
        manifest = client.call("open_snapshot")
        for item in manifest["fragments"]:
            if (not item["latest_observed"] or item["doc_id"] not in
                    {"2021-0020", "2021-0213", "2022-0064", "2022-0201", "2024-0053"}):
                continue
            row = client.call("read_fragment", snapshot=manifest["snapshot"], fragment=item["id"])
            if sha256(row["text"].encode()).hexdigest() != item["text_sha256"]:
                raise ValueError(f"Изменился текст {item['id']}")
            pages.append(row)
    args.output.write_text(json.dumps(pages, ensure_ascii=False))
    print(manifest["snapshot"], len(pages), "pages")


if __name__ == "__main__":
    main()
