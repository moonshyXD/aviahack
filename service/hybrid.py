"""Build the run index from its pinned source bytes and retrieve cross-file evidence."""
from functools import lru_cache

from agent.adapters import ScopeSearch
from .candidates import IndexedCandidates
from .domain import IndexUnavailable


@lru_cache(maxsize=2)
def encoder(name):
    from corpus_mcp.models import Model, dense_model
    return dense_model() if name == "bge-m3" else Model(name)


@lru_cache(maxsize=2048)
def passage_vector(text, name):
    return encoder(name).encode([("passage: " if name == "e5" else "") + text])[0].tolist()


def add_vectors(materials, name):
    for row in materials:
        content = row["text"] if name == "e5" else row["source_file"] + "\n" + row["text"]
        row["embedding"] = passage_vector(content[:16000], name)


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
                    hits = self.index.hits(info["index_id"], body)
                except IndexUnavailable as error:
                    entry["branches"][branch] = {"error": str(error)}
                    warning = f"Поиск {branch} неполон. Проверены явные ссылки и области применения."
                    if warning not in info["warnings"]:
                        info["warnings"].append(warning)
                    continue
                branches.append(hits)
                keys = []
                for hit in hits:
                    row = hit["_source"]
                    key = (row["doc_id"], row["section_id"], row["version"], row["source_file"])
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
