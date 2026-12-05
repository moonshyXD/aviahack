"""Build the run index from its pinned source bytes and retrieve cross-file evidence."""
from functools import lru_cache
from hashlib import sha256
import json
import logging
import math
import os
from pathlib import Path

from agent.adapters import ScopeSearch
from .candidates import IndexedCandidates
from .domain import IndexUnavailable


ADDRESS_FIELDS = ("doc_id", "section_id", "version", "source_file")


@lru_cache(maxsize=2)
def encoder(name):
    from corpus_mcp.models import Model, dense_model
    return dense_model() if name == "bge-m3" else Model(name)


@lru_cache(maxsize=2048)
def passage_vector(text, name):
    return encoder(name).encode([("passage: " if name == "e5" else "") + text])[0].tolist()


def passage_text(row):
    return (row["source_file"] + "\n" + row["text"])[:16000]


def passage_key(text):
    from corpus_mcp.fetch_models import ASSETS
    revision = ASSETS["bge-m3"][0]
    return sha256((revision + "\n" + text).encode()).hexdigest()


@lru_cache(maxsize=1)
def published_vectors(path):
    from corpus_mcp.production import DIMENSIONS

    try:
        rows = json.loads(Path(path).read_bytes())
        if not isinstance(rows, dict):
            raise ValueError("Invalid vector cache")
        return {key: vector for key, vector in rows.items()
                if isinstance(vector, list) and len(vector) == DIMENSIONS
                and all(isinstance(x, (int, float)) and math.isfinite(x) for x in vector)
                and math.isclose(sum(x * x for x in vector), 1.0, abs_tol=0.001)}
    except (OSError, ValueError, OverflowError):
        logging.warning("Could not read the published passage cache; computing embeddings on demand")
        return {}


def add_vectors(materials, name):
    cache_path = os.getenv("CORPUS_PASSAGE_CACHE") if name == "bge-m3" else None
    known = published_vectors(cache_path) if cache_path and Path(cache_path).is_file() else {}
    for row in materials:
        content = row["text"][:16000] if name == "e5" else passage_text(row)
        vector = known.get(passage_key(content)) if known and row.get("collection") == "corpus" else None
        row["embedding"] = vector if vector is not None else passage_vector(content, name)


def prepare(index, key, materials, uploads):
    info = dict(index_id=str(key), indexed=False, dense_model=None, warnings=[], queries=[])
    info["profile"] = {"lexical": "BM25", "encoder": "bge-m3", "fusion": "RRF",
                       "rank_constant": 60, "candidates_per_branch": 20, "num_candidates": 256}
    for item in materials:
        item["collection"] = "upload" if item["source_file"] in uploads else "corpus"
    try:
        encoder("bge-m3")
        add_vectors(materials, "bge-m3")
        info["dense_model"] = "bge-m3"
    except Exception as error:
        # The model is optional on installations that only support lexical retrieval.
        info["warnings"].append(f"BGE-M3 недоступен ({type(error).__name__}). Используем BM25 и сверку по правилам.")
        for row in materials:
            row.pop("embedding", None)
    try:
        index.write(key, materials, vector=info["dense_model"])
        info["indexed"] = True
    except IndexUnavailable as error:
        info["warnings"].append(f"Поисковый индекс недоступен. Выполнена сверка по правилам. {error}")
        index.discard(key)
    finally:
        for item in materials:
            item.pop("embedding", None)
    return info


class RunSearch:
    def __init__(self, source, index, info, claims):
        self.scope = ScopeSearch(claims)
        self.index = index
        self.info = info
        self.locations = IndexedCandidates(index, info["index_id"], source).sources
        self.origins = {id(claims[entry.address]): entry.source_file for entry in source.manifest()}
        self.collections = info["collections"]

    def search(self, claim):
        addresses = list(self.scope.search(claim))
        info = self.info
        if not info["indexed"]:
            return tuple(addresses)
        query = " ".join(x for x in (claim.object_id, claim.variant, claim.quote) if x).strip()
        if not query:
            return tuple(addresses)
        source_file = self.origins[id(claim)]
        entry = dict(source_file=source_file, query=query, branches={})
        info["queries"].append(entry)
        vector = None
        name = info.get("dense_model") or ("e5" if info.get("e5") else None)
        if name:
            try:
                vector = encoder(name).encode([("query: " if name == "e5" else "") + query])[0].tolist()
            except Exception as error:
                message = f"{name} для запроса недоступен ({type(error).__name__})."
                for collection in self.collections:
                    entry["branches"][collection + "." + name] = {"error": message}
                if message not in info["warnings"]:
                    info["warnings"].append(message)
        for collection in self.collections:
            filters = {"bool": {"filter": [{"term": {"collection": collection}}],
                                "must_not": [{"term": {"source_file": source_file}}]}}
            lexical = {"size": 20, "query": {"bool": {"should": [
                {"match": {"text": query}}, {"match": {"title": {"query": query, "boost": 2}}}],
                "minimum_should_match": 1, "filter": [filters]}}}
            requests = {"bm25": lexical}
            if vector is not None:
                requests[name] = {"size": 20, "knn": {"field": "embedding", "query_vector": vector,
                                                       "k": 20, "num_candidates": 256 if name == "bge-m3" else 80, "filter": filters}}
            branches = []
            locations = {}
            for name, body in requests.items():
                branch = collection + "." + name
                try:
                    hits = self.index.hits(info["index_id"], {**body, "_source": False,
                                                               "docvalue_fields": list(ADDRESS_FIELDS)})
                except IndexUnavailable as error:
                    entry["branches"][branch] = {"error": str(error)}
                    warning = f"Поиск {branch} неполон. Проверены явные ссылки и области применения."
                    if warning not in info["warnings"]:
                        info["warnings"].append(warning)
                    continue
                branches.append(hits)
                keys = []
                for hit in hits:
                    key = tuple(hit["fields"][field][0] for field in ADDRESS_FIELDS)
                    keys.append(key)
                    locations[hit["_id"]] = self.locations.get(key, ())
                entry["branches"][branch] = keys
            if len(branches) > 1:
                from corpus_mcp.ranking import fusion
                ordered = fusion(branches, "rrf")
            else:
                ordered = list(locations)
            for hit_id in ordered:
                addresses.extend(locations[hit_id])
        return tuple(dict.fromkeys(addresses))
