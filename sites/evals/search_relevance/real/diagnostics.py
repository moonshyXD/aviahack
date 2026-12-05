"""Measure constrained search and compare the ANN sweep with exact cosine on the published real pages."""
import argparse
import csv
import json
import os
from pathlib import Path

from agent.mcp_corpus import CorpusClient
from corpus_mcp.catalog import Publications
from corpus_mcp.repository import EvidenceRepository


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    root = parser.parse_args().out
    summary = json.loads((root / "summary.json").read_text())
    manifest = json.loads((root / "manifest.json").read_text())
    rows = {r["id"]: r for r in manifest["fragments"]}
    labels = list(csv.DictReader(Path(__file__).with_name("labels.tsv").open(), delimiter="\t"))
    ann = {}
    misses = {}
    for split in ("dev", "holdout"):
        raw = {v["variant"]: v["trials"] for v in map(json.loads, (root / f"{split}.jsonl").read_text().splitlines())}
        def positives(trials):
            return {r["q"]: r["ids"] for r in trials if r["repeat"] == 0 and not r["exact"] and labels[r["q"]]["required"]}
        exact = positives(raw["cosine.heading_prefixed"])
        ann[split] = {}
        for variant in (key for key in raw if key.startswith("knn.heading_prefixed.")):
            ranked = positives(raw[variant])
            recalls = [len(set(ranked[q]) & set(target)) / len(target) for q, target in exact.items()]
            ann[split][variant] = sum(recalls) / len(recalls)
        misses[split] = []
        for q, ranked in positives(raw[summary["selected"]]).items():
            got = {f"{rows[k]['doc_id']}:{rows[k]['address']['page']}" for k in ranked}
            missing = set(labels[q]["required"].split(",")) - got
            if missing:
                misses[split].append({"query": labels[q]["query"], "missing": sorted(missing)})
    constrained = {}
    os.environ["CORPUS_MCP_ALIAS"] = "aviation-corpus-benchmark"
    with CorpusClient() as client:
        pin = client.call("open_snapshot")["snapshot"]
        assert pin == manifest["benchmark"]
        for name in ("bm25", "lex_post10", "lex_post50", "knn.heading_prefixed.20.80", "knn_post.20",
                     "knn.heading_prefixed.50.256", "knn_post.50"):
            hits = 0
            count = 0
            for label in labels:
                if label["family"].startswith("exact"):
                    continue
                for target in filter(None, label["required"].split(",")):
                    doc, page = target.split(":")
                    answer = client.call("search_fragments", snapshot=pin, query=label["query"],
                                         variant=name, document=doc, limit=10)["hits"]
                    hits += any(r["doc_id"] == doc and r["address"]["page"] == int(page) for r in answer)
                    count += 1
            constrained[name] = {"page_found": hits, "cases": count}
    platform = Publications(os.getenv("CORPUS_MCP_SEARCH_URL", "http://127.0.0.1:19201"),
                            "aviation-corpus-benchmark", None)
    support = {}
    for name, body in {"rank_rrf": {"query": {"match": {"text": "aviation"}}, "rank": {"rrf": {}}},
                       "retriever": {"retriever": {"standard": {"query": {"match_all": {}}}}}}.items():
        res = platform.http.post(platform.endpoint + "/" + pin + "/_search", json=body, timeout=10)
        support[name] = {"status": res.status_code, "type": res.json().get("error", {}).get("type")}
    (root / "diagnostics.json").write_text(json.dumps({"ann_overlap_top10": ann, "constrained": constrained,
        "misses": misses, "es_api": support}, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
