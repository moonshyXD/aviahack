"""Read-only probe for the sites worktree's configured MCP server and published index."""
from hashlib import sha256
import json
from concurrent.futures import ThreadPoolExecutor

from agent.mcp_corpus import CorpusClient


def main():
    with CorpusClient() as client:
        manifest = client.call("open_snapshot")
        snapshot = manifest["snapshot"]
        rows = {r["id"]: r for r in manifest["fragments"] if r["latest_observed"]}
        docs = sorted({row["doc_id"] for row in rows.values()})[:3]
        if len(docs) < 3:
            raise ValueError("Нужно три опубликованных документа для проверки адресного поиска")

        def verify(doc):
            hits = client.call("search_fragments", snapshot=snapshot, query=doc + " page 1", limit=3)["hits"]
            if not hits or hits[0]["id"] not in rows:
                raise ValueError("Нет ожидаемой страницы " + doc)
            row = rows[hits[0]["id"]]
            source = client.call("read_fragment", snapshot=snapshot, fragment=row["id"])
            if (source["doc_id"] != doc or not source["source_url"]
                    or source["address"] != row["address"]
                    or sha256(source["text"].encode()).hexdigest() != row["text_sha256"]):
                raise ValueError("Неверный источник страницы " + doc)
            return dict(document=doc, fragment=row["id"], text_sha256=row["text_sha256"])

        with ThreadPoolExecutor(max_workers=3) as pool:
            verified = list(pool.map(verify, docs))
        try:
            client.call("read_fragment", snapshot=snapshot, fragment="missing-qa-locator")
        except ValueError as exc:
            if "does not belong" not in str(exc):
                raise
        else:
            raise ValueError("Источник вернул отсутствующую страницу")
    print(json.dumps(dict(snapshot=snapshot, pages=len(rows), verified=verified, missing_rejected=True)))


if __name__ == "__main__":
    main()
