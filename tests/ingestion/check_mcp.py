"""Run against the local stack with a separate short-lived publication alias."""
import json
import os
from pathlib import Path

import requests

from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.mcp_corpus import CorpusClient, CorpusSnapshot
from agent.usecases import Analyzer, alerts
from corpus_mcp.repository import EvidenceRepository
from ingestion.search import CorpusSearch


def rejected(client, name, **args):
    try:
        client.call(name, **args)
    except ValueError:
        return
    raise AssertionError(f"Unexpected success: {name}")


def main():
    endpoint = os.getenv("CORPUS_WRITER_URL", "http://127.0.0.1:19200")
    alias = "aviation-corpus-check"
    writer = CorpusSearch(endpoint, alias)
    for name in (alias, alias + "-previous"):
        assert requests.get(endpoint + "/_alias/" + name, timeout=5).status_code == 404, "test alias in use"
    res = requests.post(endpoint + "/aviation-corpus-fragments/_search",
                        json={"size": 2, "query": {"match_all": {}}, "_source": {"excludes": [
                            "heading_prefixed", "heading_raw", "text_prefixed", "text_raw"]}}, timeout=10)
    res.raise_for_status()
    rows = [{"id": h["_id"], **h["_source"]} for h in res.json()["hits"]["hits"]]
    first, second = rows
    os.environ["CORPUS_MCP_ALIAS"] = alias
    created = []
    def publish(batch):
        writer.publish(batch)
        response = requests.get(endpoint + "/_alias/" + alias, timeout=10)
        response.raise_for_status()
        index, = response.json()
        created.append(index)

    try:
        publish([first])
        with CorpusClient() as client:
            advertised = client.portal.call(client.session.list_tools).tools
            assert {t.name for t in advertised} == {"open_snapshot", "read_fragment", "search_fragments", "read_original"}
            assert all(t.annotations.readOnlyHint for t in advertised)
            old = CorpusSnapshot(client)
            knowledge = read_knowledge(Path(__file__).resolve().parents[2] / "docs/agent")
            prior = Analyzer(knowledge, GrammarExtractor(), old.candidates).analyze(old)
            a = old.snapshot
            assert first["text"] == client.call("read_fragment", snapshot=a, fragment=first["id"])["text"]
            rejected(client, "read_fragment", snapshot=a, fragment=second["id"])
            rejected(client, "read_original", snapshot=a, fragment=second["id"])
            publish([second])
            new = CorpusSnapshot(client)
            b = new.snapshot
            incremental = Analyzer(knowledge, GrammarExtractor(), new.candidates).analyze(new, prior)
            full = Analyzer(knowledge, GrammarExtractor(), ScopeSearch).analyze(new)
            assert incremental.findings() == full.findings()
            assert alerts(prior, incremental) == alerts(prior, full)
            assert a != b
            for pin, row in ((a, first), (b, second)):
                assert client.call("read_fragment", snapshot=pin, fragment=row["id"])["text"] == row["text"]
                query = f"{row['doc_id']} page {row['address']['page']}"
                hits = client.call("search_fragments", snapshot=pin, query=query, variant="bm25")["hits"]
                assert [hit["id"] for hit in hits] == [row["id"]]
            rejected(client, "read_fragment", snapshot=b, fragment=first["id"])
            publish(rows)
            rejected(client, "read_fragment", snapshot=a, fragment=first["id"])
            rejected(client, "search_fragments", snapshot=a, query="airworthiness")
            assert client.call("read_fragment", snapshot=b, fragment=second["id"])["text"] == second["text"]
        repo = EvidenceRepository()
        with repo.conn:
            permissions = repo.conn.execute("""SELECT current_user AS role,
                has_table_privilege(current_user,'corpus.mcp_fragments','SELECT') AS read,
                has_table_privilege(current_user,'corpus.observations','INSERT') AS write,
                current_setting('transaction_read_only') AS readonly""").fetchone()
        assert permissions == {"role": "corpus_mcp", "read": True, "write": False, "readonly": "on"}
        reader = os.getenv("CORPUS_MCP_SEARCH_URL", "http://127.0.0.1:19201")
        assert requests.put(reader + "/" + alias + "/_doc/test", timeout=5).status_code == 403
        print(json.dumps({"two_generations": True, "expired_snapshot_refused": True,
                          "cross_snapshot_read_refused": True, "tools": len(advertised), "permissions": permissions,
                          "controlled_real_page_change": {"findings": len(full.findings()), "alerts": len(alerts(prior, full))}}))
    finally:
        for index in created:
            requests.delete(endpoint + "/" + index, timeout=10)


if __name__ == "__main__":
    main()
