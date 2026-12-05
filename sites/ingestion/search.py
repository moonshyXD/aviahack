from collections.abc import Iterable
from itertools import batched
import json
from uuid import uuid4

import requests

from corpus_mcp.production import DIMENSIONS, VECTOR_FIELD


ALIAS = "aviation-corpus-fragments"


class CorpusSearch:
    def __init__(self, endpoint: str, alias: str = ALIAS):
        self.endpoint = endpoint.rstrip("/")
        self.alias = alias

    def publish(self, materials: Iterable[dict], vector_fields: tuple[str, ...] = ()) -> int:
        index = f"{self.alias}-{uuid4().hex}"
        with requests.Session() as session:
            def request(method, path, **kwargs):
                response = session.request(method, self.endpoint + "/" + path, timeout=(5, 90), **kwargs)
                response.raise_for_status()
                return response.json()

            def indices(alias):
                response = session.get(self.endpoint + "/_alias/" + alias, timeout=15)
                if response.status_code == 404:
                    return []
                response.raise_for_status()
                return list(response.json())

            retained_alias = self.alias + "-previous"
            previous = indices(self.alias)
            expired = indices(retained_alias)
            keys = ("edition_id", "namespace", "doc_id", "edition_key", "fragment_id", "artifact_sha",
                    "record_source", "language_code", "parser_version", "locator_key", "source_filename", "source_url", "s3_bucket", "s3_key")
            properties = {key: {"type": "keyword", "ignore_above": 2048} for key in keys}
            properties.update(latest_observed={"type": "boolean"}, observed_at={"type": "date"},
                              text={"type": "text"}, title={"type": "text"}, address={"type": "object", "enabled": False})
            properties.update({name: {"type": "dense_vector", "dims": DIMENSIONS if name == VECTOR_FIELD else 384, "index": True, "similarity": "cosine"}
                               for name in vector_fields})
            mapping = {"dynamic": "strict", "properties": properties}
            if vector_fields:
                mapping["_source"] = {"excludes": list(vector_fields)}
            request("PUT", index, json={"settings": {"number_of_replicas": 0}, "mappings": mapping})
            count = 0
            try:
                for batch in batched(materials, 200):
                    lines = []
                    for row in batch:
                        doc = dict(row)
                        lines.append(json.dumps({"create": {"_id": doc.pop("id")}}))
                        lines.append(json.dumps(doc, ensure_ascii=False))
                    result = request("POST", index + "/_bulk", data=("\n".join(lines) + "\n").encode(),
                                     headers={"Content-Type": "application/x-ndjson"})
                    if result.get("errors") is not False or len(result.get("items", [])) != len(batch):
                        raise RuntimeError("Elasticsearch rejected one or more fragments")
                    count += len(batch)
                refreshed = request("POST", index + "/_refresh")
                total = request("GET", index + "/_count")
                if refreshed["_shards"]["failed"] or total["_shards"]["failed"] or total["count"] != count:
                    raise RuntimeError("Incomplete corpus index")
                request("PUT", index + "/_settings", json={"index.blocks.write": True})
            except Exception:
                request("DELETE", index)
                raise
            actions = [{"remove": {"alias": self.alias, "index": old, "must_exist": True}} for old in previous]
            actions.extend({"remove": {"alias": retained_alias, "index": old, "must_exist": True}} for old in expired)
            actions.extend({"add": {"alias": retained_alias, "index": old}} for old in previous)
            actions.append({"add": {"alias": self.alias, "index": index}})
            result = request("POST", "_aliases", json={"actions": actions})
            if not result.get("acknowledged") or result.get("errors"):
                raise RuntimeError("Elasticsearch did not confirm the corpus alias")
            for old in expired:
                if old not in previous and old.startswith(self.alias + "-"):
                    request("DELETE", old)
            return count
