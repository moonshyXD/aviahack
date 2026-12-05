import argparse
from collections import defaultdict
import csv
from hashlib import sha256
from itertools import batched
import json
from math import ceil
from pathlib import Path
import random
import re
from time import perf_counter
from uuid import uuid4

import numpy as np
import onnxruntime as ort
import requests
from tokenizers import Tokenizer

from corpus_mcp.ranking import fusion


ROOT = Path(__file__).parent
DIMS = {"small": 384, "base": 768, "m3": 1024}
MODELS = {
    "bm25": (None, "bm25", 20, "lexical"),
    "bm25+e5-small/rrf20": ("small", "bm25", 20, "rrf"),
    "bm25+e5-small/native20": ("small", "bm25", 20, "native"),
    "bm25+e5-small/native50": ("small", "bm25", 50, "native"),
    "bm25+e5-base/rrf20": ("base", "bm25", 20, "rrf"),
    "bm25+bge-m3-dense/rrf20": ("m3", "bm25", 20, "rrf"),
    "bge-m3-sparse+e5-small/rrf20": ("small", "sparse", 20, "rrf"),
    "bge-m3-sparse+dense/rrf20": ("m3", "sparse", 20, "rrf"),
}
STAGES = {"small": tuple(MODELS)[:4], "base": tuple(MODELS)[:5], "all": tuple(MODELS)}
EXACT = re.compile(r"(\d{4}-\d{4})(R\d+)?\s+(?:page|стр\.?|страница)\s+(\d+)", re.I)
ID_FIELDS = ("doc_id", "edition_id", "edition_key", "fragment_id", "locator_key")


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def digest(path):
    checksum = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


class Encoder:
    def __init__(self, name, model_dir, expected):
        weights = model_dir / name / "model_quantized.onnx"
        tokenizer = model_dir / name / "tokenizer.json"
        self.hashes = {"weights_sha256": digest(weights), "tokenizer_sha256": digest(tokenizer)}
        if self.hashes != expected:
            raise ValueError(f"Model files do not match the recorded run: {name}")
        self.name = name
        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.special = {self.tokenizer.token_to_id(t) for t in ("<s>", "</s>", "<pad>", "<unk>")}
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        self.tokenizer.enable_truncation(max_length=512)
        cfg = ort.SessionOptions()
        cfg.intra_op_num_threads = 2
        cfg.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(weights), cfg, providers=["CPUExecutionProvider"])
        self.outputs = [spec.name for spec in self.session.get_outputs()][:2 if name == "m3" else 1]
        print(name, "outputs", self.outputs, flush=True)

    def encode(self, texts):
        encoded = self.tokenizer.encode_batch(texts)
        arrays = {}
        for spec in self.session.get_inputs():
            attr = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}[spec.name]
            arrays[spec.name] = np.asarray([getattr(e, attr) for e in encoded], dtype=np.int64)
        outputs = self.session.run(self.outputs, arrays)
        dense = outputs[0]
        if self.name != "m3":
            mask = arrays["attention_mask"][:, :, None].astype(np.float32)
            dense = (dense * mask).sum(axis=1) / mask.sum(axis=1)
        dense = dense / np.linalg.norm(dense, axis=1, keepdims=True)
        assert dense.shape == (len(texts), DIMS[self.name]) and np.isfinite(dense).all()
        if self.name != "m3":
            return [(v.tolist(), {}) for v in dense]
        sparse = []
        weights = outputs[1].reshape(arrays["input_ids"].shape)
        for ids, mask, weights_row in zip(arrays["input_ids"], arrays["attention_mask"], weights, strict=True):
            token_weights = {}
            for token, valid, weight in zip(ids, mask, weights_row, strict=True):
                if valid and token not in self.special and weight > 0:
                    key = f"t{token}"
                    token_weights[key] = max(token_weights.get(key, 0), float(weight))
            sparse.append(token_weights)
        return list(zip(dense.tolist(), sparse, strict=True))


class Stand:
    def __init__(self, endpoint, encoders):
        self.endpoint = endpoint.rstrip("/")
        assert re.fullmatch(r"http://127\.0\.0\.1:\d+", self.endpoint)
        self.index = "/vendace-model-bench-" + uuid4().hex
        self.session = requests.Session()
        self.encoders = encoders

    def request(self, method, path, **kwargs):
        response = self.session.request(method, self.endpoint + path, timeout=(3, 60), **kwargs)
        if not response.ok:
            raise RuntimeError(f"Elasticsearch {response.status_code}: {response.text[:2000]}")
        return response.json()

    def publish(self, corpus, manifest_hash, work):
        props = {key: {"type": "keyword"} for key in ID_FIELDS}
        props.update(text={"type": "text"}, title={"type": "text"}, latest_observed={"type": "boolean"})
        for name in self.encoders:
            props[name] = {"type": "dense_vector", "dims": DIMS[name], "index": True, "similarity": "cosine"}
        if "m3" in self.encoders:
            props["m3_tokens"] = {"type": "rank_features"}
        response = self.request("PUT", self.index + "?wait_for_active_shards=1&timeout=10s",
                                json={"settings": {"number_of_shards": 1, "number_of_replicas": 0},
                                      "mappings": {"properties": props, "dynamic": "strict"}})
        assert response["shards_acknowledged"], "The benchmark primary shard is unavailable"
        vectors = {}
        for name, encoder in self.encoders.items():
            weights_hash = encoder.hashes["weights_sha256"]
            cache = work / f"vectors-{manifest_hash[:12]}-{name}-{weights_hash[:12]}.json"
            if cache.exists():
                vectors[name] = json.loads(cache.read_text())
                continue
            texts = [row["title"] + "\n" + row["text"] for row in corpus]
            vectors[name] = [result for batch in batched(texts, 4) for result in encoder.encode(batch)]
            write(cache, vectors[name])
            print("embedded", name, len(texts), flush=True)
        lines = []
        for i, row in enumerate(corpus):
            indexed = {k: row[k] for k in props if k in row}
            for name in self.encoders:
                indexed[name] = vectors[name][i][0]
            if "m3" in vectors:
                indexed["m3_tokens"] = vectors["m3"][i][1]
            lines.extend([json.dumps({"create": {"_id": row["id"]}}), json.dumps(indexed, ensure_ascii=False)])
        for batch in batched(lines, 40):
            payload = ("\n".join(batch) + "\n").encode("utf-8")
            result = self.request("POST", self.index + "/_bulk", data=payload,
                                  headers={"Content-Type": "application/x-ndjson"})
            assert not result["errors"], [item for item in result["items"] if "error" in item["create"]][:3]
        assert self.request("POST", self.index + "/_refresh")["_shards"]["failed"] == 0
        assert self.request("GET", self.index + "/_count")["count"] == len(corpus)
        print("indexed", len(corpus), flush=True)

    def search(self, limit, **body):
        response = self.request("POST", self.index + "/_search?allow_partial_search_results=false",
                                json={"size": limit, "_source": False, **body})
        assert not response["timed_out"] and response["_shards"]["failed"] == 0
        return response["hits"]["hits"]

    def rank(self, variant, query):
        dense_name, lexical_name, pool, mode = MODELS[variant]
        filters = [{"term": {"latest_observed": True}}]
        exact = EXACT.fullmatch(query)
        if exact:
            filters.extend([{"term": {"doc_id": exact[1]}}, {"term": {"locator_key": "page:" + exact[3]}}])
            if exact[2]:
                filters.append({"term": {"edition_key": exact[2].upper()}})
            hits = self.search(10, query={"bool": {"filter": filters}}, sort=["edition_id", "fragment_id"])
            return [hit["_id"] for hit in hits]

        outputs = set(filter(None, (dense_name, "m3" if lexical_name == "sparse" else None)))
        computed = {name: self.encoders[name].encode([query])[0] for name in sorted(outputs)}
        if lexical_name == "bm25":
            clauses = [{"match": {"text": query}}, {"match": {"title": {"query": query, "boost": 2}}}]
        else:
            clauses = [{"rank_feature": {"field": f"m3_tokens.{key}", "linear": {}, "boost": weight}}
                       for key, weight in computed["m3"][1].items()]
        lexical = {"bool": {"should": clauses, "minimum_should_match": 1, "filter": filters}}
        if mode == "lexical":
            return [hit["_id"] for hit in self.search(10, query=lexical)]

        knn = {"field": dense_name, "query_vector": computed[dense_name][0], "k": pool,
               "num_candidates": 256, "filter": filters}
        if mode == "native":
            candidates = 80 if pool == 20 else 256
            hits = self.search(10, query=lexical, knn=dict(knn, boost=30, num_candidates=candidates))
            return [hit["_id"] for hit in hits]
        lex_hits = self.search(pool, query=lexical)
        dense_hits = self.search(pool, knn=knn)
        return fusion((lex_hits, dense_hits), "rrf")[:10]


def summaries(variants, rows, labels):
    summary = {}
    for split in ("dev", "holdout", "new"):
        summary[split] = {}
        for variant in variants:
            trials = [r for r in rows if r["split"] == split and r["variant"] == variant]
            positives = [r for r in trials if r["required"] and not r["exact"]]
            first_pass = [r for r in positives if r["repeat"] == 0]
            multiple = [r for r in first_pass if len(r["required"]) > 1]
            times = sorted(r["ms"] for r in positives)
            exact = [r for r in trials if r["exact"] and r["repeat"] == 0]
            for label in labels:
                rankings = [tuple(r["hits"]) for r in trials if r["query"] == label["query"]]
                assert len(set(rankings)) <= 1, (split, variant, label["query"])
            summary[split][variant] = {
                "count": len(first_pass),
                "all_at_5": sum(set(r["required"]) <= set(r["hits"][:5]) for r in first_pass),
                "all_at_10": sum(set(r["required"]) <= set(r["hits"]) for r in first_pass),
                "first": sum(bool(set(r["required"]) & set(r["hits"][:1])) for r in first_pass),
                "multi_count": len(multiple),
                "multi_at_10": sum(set(r["required"]) <= set(r["hits"]) for r in multiple),
                "p95_ms": round(times[ceil(0.95 * len(times)) - 1], 2),
                "exact": sum(set(r["required"]) == set(r["hits"]) for r in exact),
                "exact_count": len(exact),
                "misses": [{"query": r["query"], "missing": sorted(set(r["required"]) - set(r["hits"]))}
                           for r in first_pass if not set(r["required"]) <= set(r["hits"])],
            }
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=STAGES, default="all")
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    variants = STAGES[args.stage]
    names = ("small", "base", "m3")[:{"small": 1, "base": 2, "all": 3}[args.stage]]
    corpus = json.loads((args.work / "corpus.json").read_text())
    manifest_hash = digest(args.work / "manifest.json")
    original_labels = ROOT.parent / "labels.tsv"
    new_labels = ROOT / "labels.tsv"
    reference = json.loads((ROOT / "summary.json").read_text())
    if (manifest_hash, digest(original_labels), digest(new_labels)) != (
        reference["manifest_sha256"], reference["labels_sha256"], reference["new_labels_sha256"]
    ):
        raise ValueError("Corpus manifest or labels do not match the recorded run")
    manifest = json.loads((args.work / "manifest.json").read_text())
    if len(corpus) != manifest["count"] or any(
        {k: v for k, v in row.items() if k != "text"} != entry
        or sha256(row["text"].encode()).hexdigest() != entry["text_sha256"]
        for row, entry in zip(corpus, manifest["fragments"], strict=True)
    ):
        raise ValueError("Corpus pages do not match the manifest")
    labels = []
    for path in (original_labels, new_labels):
        with path.open() as stream:
            labels.extend(csv.DictReader(stream, delimiter="\t"))
    addresses = {r["id"]: f'{r["doc_id"]}:{r["address"]["page"]}' for r in corpus if r["latest_observed"]}
    for label in labels:
        required = list(filter(None, label["required"].split(",")))
        assert set(required) <= set(addresses.values())
        label["required"] = required
        label["exact"] = label["family"].startswith("exact")
    rng = random.Random(13871)
    encoders = {name: Encoder(name, args.models, reference["models"][name]) for name in names}
    stand = Stand(args.endpoint, encoders)
    version = stand.request("GET", "/")["version"]["number"]
    assert version == "8.11.0"
    try:
        stand.publish(corpus, manifest_hash, args.work)
        for variant in variants:
            stand.rank(variant, "aircraft inspection maintenance requirements schedule")
        rows = []
        for repeat in range(args.repeats):
            tasks = [(variant, label) for variant in variants for label in labels]
            rng.shuffle(tasks)
            for variant, label in tasks:
                mark = perf_counter()
                hits = stand.rank(variant, label["query"])
                ms = (perf_counter() - mark) * 1000
                rows.append(dict(label, variant=variant, repeat=repeat, ms=ms, hits=[addresses[key] for key in hits]))
            print(args.stage, "repeat", repeat + 1, "of", args.repeats, flush=True)
        write(args.work / f"rankings-{args.stage}.json", rows)
        report = {"elasticsearch": version, "manifest_sha256": manifest_hash,
                  "labels_sha256": digest(original_labels), "new_labels_sha256": digest(new_labels),
                  "models": {name: encoder.hashes for name, encoder in encoders.items()}, "repeats": args.repeats,
                  "results": summaries(variants, rows, labels)}
        write(args.work / f"summary-{args.stage}.json", report)
    finally:
        stand.request("DELETE", stand.index)


if __name__ == "__main__":
    main()
