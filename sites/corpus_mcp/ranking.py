from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import batched
import re

from . import production
from .production import VARIANT as DEFAULT


@dataclass(frozen=True)
class Config:
    method: str
    field: str = "heading_prefixed"
    depth: int = 20
    candidates: int = 80
    weight: float = 30

    @property
    def vector_fields(self):
        if self.method in {"native", "rrf", "normalized", "knn", "knn_post", "cosine", "bge"}:
            return (self.field,)
        return ()


CONFIGS = {name: Config(name) for name in ("bm25", "text", "phrase_boost", "phrase", "lex_post10", "lex_post50")}
for field in ("heading_prefixed", "text_prefixed", "heading_raw", "text_raw"):
    CONFIGS[f"cosine.{field}"] = Config("cosine", field)
    for depth, candidates in ((20, 25), (20, 80), (20, 256), (50, 55), (50, 256)):
        for method in ("knn", "rrf", "normalized"):
            CONFIGS[f"{method}.{field}.{depth}.{candidates}"] = Config(method, field, depth, candidates)
    for depth, candidates in ((20, 80), (50, 256)):
        CONFIGS[f"native.{field}.{depth}.30"] = Config("native", field, depth, candidates)
for weight in (1, 5, 20):
    CONFIGS[f"native.heading_prefixed.20.{weight}"] = Config("native", weight=weight)
for depth in (20, 50):
    CONFIGS[f"knn_post.{depth}"] = Config("knn_post", depth=depth, candidates=80 if depth == 20 else 256)
for depth, budgets in {10: (15, 80, 256, 1024), 20: (25, 80, 256, 1024),
                       50: (55, 80, 256, 1024), 100: (105, 256, 1024, 2000)}.items():
    for budget in budgets:
        CONFIGS[f"knn.heading_prefixed.{depth}.{budget}"] = Config("knn", depth=depth, candidates=budget)
CONFIGS["bge"] = Config("bge", depth=50, candidates=200)


# Compatibility cases from the earlier lexical and weight-sweep experiments.
DIAGNOSTICS = {"lex_post5": Config("lex_post5"), "text_unrouted": Config("text"),
               "cosine_unrouted": Config("cosine"), "rrf.heading_prefixed.50.200": Config("rrf", depth=50, candidates=200)}
for depth in (5, 10, 50):
    DIAGNOSTICS[f"text_post{depth}"] = Config(f"text_post{depth}")
for depth in (15, 20):
    DIAGNOSTICS[f"rrf.heading_prefixed.{depth}.80"] = Config("rrf", depth=depth)
    for weight in (.05, .1, .2, .25, .3, .5, .75, 1, 1.5, 2, 3, 4, 5, 7.5, 10, 15, 20, 25, 30, 40, 50, 60, 75, 100):
        name = f"native.heading_prefixed.{depth}.{weight}"
        DIAGNOSTICS[name] = Config("native", depth=depth, weight=weight)
DIAGNOSTICS = {k: v for k, v in DIAGNOSTICS.items() if k not in CONFIGS}
ALL_CONFIGS = CONFIGS | DIAGNOSTICS | {
    DEFAULT: Config("rrf", production.VECTOR_FIELD, production.DEPTH, production.CANDIDATES),
}


def fusion(branches, method):
    scores = defaultdict(float)
    for hits in branches:
        if not hits:
            continue
        lo, hi = min(h["_score"] for h in hits), max(h["_score"] for h in hits)
        for pos, hit in enumerate(hits, 1):
            if method == "normalized":
                value = (hit["_score"] - lo) / (hi - lo) if hi > lo else 1.0
            else:
                value = 1.0 / (60 + pos)
            scores[hit["_id"]] += value
    return sorted(scores, key=lambda key: (-scores[key], key))


class Retrieval:
    def __init__(self, catalog):
        self.catalog = catalog

    def search(self, generation, query, limit, variant=None, document=None):
        members = self.catalog.members(generation)
        ids = self.search_ids(generation, query, limit, variant, document)
        return [members[key] for key in ids]

    def search_ids(self, generation, query, limit, variant=None, document=None, *, latest_only=True):
        text = query.strip()
        if not 1 <= limit <= 50 or not 1 <= len(text) <= 1000:
            raise ValueError("Invalid limit or query")
        requested = variant
        variant = variant or DEFAULT
        if variant not in ALL_CONFIGS:
            raise ValueError("Unknown search configuration")
        exact = re.fullmatch(r"(\d{4}-\d{4})(R\d+)?\s+(?:page|стр\.?|страница)\s+(\d+)", text, re.I)
        filters = [{"term": {"latest_observed": True}}] if latest_only else []
        if document:
            filters.append({"term": {"doc_id": document}})
        if exact and not variant.endswith("_unrouted"):
            filters.extend([{"term": {"doc_id": exact[1]}}, {"term": {"locator_key": "page:" + exact[3]}}])
            if exact[2]:
                filters.append({"term": {"edition_key": exact[2].upper()}})
            hits = self.catalog.query(generation, {"size": limit, "query": {"bool": {"filter": filters}},
                                                  "sort": ["edition_id", "fragment_id"], "_source": False})
            ids = [hit["_id"] for hit in hits]
        else:
            if variant == DEFAULT and not self.has_dense_vectors(generation):
                if requested is not None:
                    raise ValueError("This publication has no BGE-M3 vectors")
                variant = "bm25"  # Pinned publications created before the dense field existed.
            if variant != DEFAULT and self.catalog.alias != "aviation-corpus-benchmark" and ALL_CONFIGS[variant].vector_fields:
                raise ValueError("Vector configurations require the aviation-corpus-benchmark publication")
            ids = self.rank(generation, text, filters, variant, limit)
        return ids[:limit]

    @lru_cache(maxsize=4)
    def has_dense_vectors(self, generation):
        return bool(self.catalog.query(generation, {"query": {"exists": {"field": production.VECTOR_FIELD}},
                                                    "size": 1, "_source": False}))

    @cached_property
    def dense_encoder(self):
        from .models import dense_model
        return dense_model()

    @cached_property
    def encoder(self):
        from .models import Model
        return Model("e5")

    @cached_property
    def reranker(self):
        from .models import Model
        return Model("bge")

    def rank(self, generation, query, filters, variant, limit):
        cfg = ALL_CONFIGS[variant]
        lexical = {"bool": {"should": [{"match": {"text": query}}, {"match": {"title": {"query": query, "boost": 2}}}],
                            "minimum_should_match": 1}}
        phrases = [{"match_phrase": {name: {"query": query, "boost": boost}}} for name, boost in (("text", 2), ("title", 4))]
        if cfg.method == "text" or cfg.method.startswith("text_post"):
            lexical = {"match": {"text": query}}
        elif cfg.method == "phrase":
            lexical = {"bool": {"should": phrases, "minimum_should_match": 1}}
        elif cfg.method == "phrase_boost":
            lexical = {"bool": {"must": [lexical], "should": phrases}}
        scoped = {"bool": {"must": [lexical], "filter": filters}}
        def search(**kwargs):
            return self.catalog.query(generation, {"_source": False, **kwargs})

        if cfg.method in ("bm25", "text", "phrase_boost", "phrase"):
            hits = search(query=scoped, size=limit)
        elif cfg.method.startswith(("lex_post", "text_post")):
            pool = int(cfg.method.split("post")[1])
            hits = search(query=lexical, size=pool)
            return self.postfilter(generation, hits, filters)[:limit]
        else:
            text = "query: " + query if cfg.field.endswith("prefixed") else query
            encoder = self.dense_encoder if cfg.field == production.VECTOR_FIELD else self.encoder
            vector = encoder.encode([text])[0].tolist()
            knn = {"field": cfg.field, "query_vector": vector, "k": cfg.depth,
                   "num_candidates": cfg.candidates, "filter": filters}
            if cfg.method == "native":
                hits = search(query=scoped, knn=dict(knn, boost=cfg.weight), size=limit)
            elif cfg.method == "cosine":
                score = {"source": f"cosineSimilarity(params.v, '{cfg.field}') + 1.0", "params": {"v": vector}}
                hits = search(query={"script_score": {"query": {"bool": {"filter": filters}}, "script": score}}, size=limit)
            elif cfg.method == "knn_post":
                del knn["filter"]
                return self.postfilter(generation, search(knn=knn, size=cfg.depth), filters)[:limit]
            elif cfg.method == "knn":
                hits = search(knn=knn, size=min(cfg.depth, limit))
            else:
                ids = fusion((search(query=scoped, size=cfg.depth), search(knn=knn, size=cfg.depth)), cfg.method)
                if cfg.method == "bge":
                    return self.rerank(generation, query, ids[:40])[:limit]
                return ids[:limit]
        return [hit["_id"] for hit in hits]

    def postfilter(self, generation, hits, filters):
        members = self.catalog.members(generation)
        return [h["_id"] for h in hits if all(members[h["_id"]].get(k) == v
                for condition in filters for k, v in condition["term"].items())]

    def rerank(self, generation, query, keys):
        rows = self.catalog.query(generation, {"_source": ["text", "title"], "size": len(keys),
            "query": {"ids": {"values": keys}}}) if keys else []
        docs = {h["_id"]: h["_source"] for h in rows}
        scores = {}
        for group in batched(keys, 8):
            pairs = [(query, (docs[k]["title"] or "") + "\n" + docs[k]["text"]) for k in group]
            scores.update(zip(group, self.reranker.encode(pairs), strict=True))
        return sorted(keys, key=lambda k: -scores[k])
