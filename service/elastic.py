import json
import logging
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .domain import IndexUnavailable


class Elasticsearch:
    def __init__(self, endpoint: str):
        self.endpoint = endpoint.rstrip("/")

    def _request(self, method, path, body=None, ndjson=False, timeout=None):
        data = body if ndjson else json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/x-ndjson" if ndjson else "application/json"}
        request = Request(self.endpoint + path, method=method, data=data, headers=headers)
        try:
            # Index creation and bulk writes may wait for a primary shard to start.
            if timeout is None:
                timeout = 60 if method == "PUT" or ndjson or path.endswith("/_refresh") else 10
            with urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            try:
                reason = json.loads(error.read()).get("error", {}).get("type")
            except (ValueError, AttributeError):
                reason = None
            if method == "DELETE" and error.code == 404:
                return None
            if method == "PUT" and reason == "resource_already_exists_exception":
                return None
            raise IndexUnavailable(f"Elasticsearch вернул HTTP {error.code}.") from error
        except (URLError, OSError, ValueError) as error:
            raise IndexUnavailable("Нет ответа Elasticsearch. Можно повторить синхронизацию.") from error

    def mark_snapshot_ready(self, index_id, fingerprint):
        self._request("PUT", f"/trout-{index_id}/_mapping", {"_meta": {"snapshot_key": fingerprint}})
        self._request("PUT", f"/trout-{index_id}/_settings", {"index.blocks.write": True})

    def present(self, index_id, fingerprint=None):
        name = f"trout-{index_id}"
        try:
            result = self._request("GET", f"/{name}/_mapping")
            mapping = result[name]["mappings"]
            return fingerprint is None or mapping.get("_meta", {}).get("snapshot_key") == fingerprint
        except IndexUnavailable as error:
            if isinstance(error.__cause__, HTTPError) and error.__cause__.code == 404:
                return False
            raise

    def remove(self, index_id):
        self._request("DELETE", f"/trout-{index_id}")

    def discard(self, run_id):
        try:
            self.remove(run_id)
        except IndexUnavailable:
            logging.warning("Could not remove temporary search index %s", run_id)

    def write(self, run_id, materials, vector=False):
        index = f"/trout-{run_id}"
        properties = {key: {"type": "keyword"} for key in ("source_file", "section_id", "doc_id", "version")}
        properties["text"] = {"type": "text"} if vector == "bge-m3" else {"type": "text", "analyzer": "russian"}
        properties["title"] = {"type": "text"}
        if vector:
            properties["embedding"] = {"type": "dense_vector", "dims": 1024 if vector == "bge-m3" else 384, "index": True, "similarity": "cosine"}
        properties["collection"] = {"type": "keyword"}
        mappings = {"properties": properties}
        if vector:
            mappings["_source"] = {"excludes": ["embedding"]}
        self._request("PUT", index, {"settings": {"number_of_replicas": 0}, "mappings": mappings})
        for offset in range(0, len(materials), 200):
            lines = []
            for number, item in enumerate(materials[offset:offset + 200], start=offset):
                lines.append(json.dumps({"index": {"_id": str(number)}}))
                document = dict(item, title=item["source_file"]) if vector == "bge-m3" else item
                lines.append(json.dumps(document, ensure_ascii=False))
            result = self._request("POST", index + "/_bulk", ("\n".join(lines) + "\n").encode(), ndjson=True)
            if result.get("errors") is not False:
                raise IndexUnavailable("Elasticsearch не принял часть материалов.")
        refresh = self._request("POST", index + "/_refresh")
        if refresh["_shards"]["failed"]:
            raise IndexUnavailable("Elasticsearch не подтвердил обновление индекса.")

    def restore_snapshot(self, generation, materials, fingerprint, scope):
        from .hybrid import profile_key
        try:
            actual = profile_key(materials, scope)
        except ImportError as error:
            raise IndexUnavailable("Для восстановления требуется BGE-M3.") from error
        if actual != fingerprint:
            raise IndexUnavailable("Для восстановления требуется исходная версия поискового профиля.")
        self.restore(generation, materials, "bge-m3")

    def restore(self, run_id, materials, vector):
        if vector:
            from .hybrid import add_vectors
            try:
                add_vectors(materials, "e5" if vector is True else vector)
            except Exception as error:
                raise IndexUnavailable(f"Не удалось восстановить векторы {vector} ({type(error).__name__}).") from error
        self.write(run_id, materials, vector=vector)

    def search(self, run_id, query):
        body = {"size": 50, "query": {"match": {"text": query}}}
        return [item["_source"] for item in self.hits(run_id, body)]

    def hits(self, run_id, body):
        query = {"_source": {"excludes": ["embedding"]}, **body}
        path = f"/trout-{run_id}/_search?allow_partial_search_results=false"
        try:
            result = self._request("POST", path, query)
        except IndexUnavailable as error:
            cause = error.__cause__
            if not isinstance(cause, TimeoutError) and not isinstance(getattr(cause, "reason", None), TimeoutError):
                raise
            # Retrying the identical read is safe for an immutable run index.
            logging.warning("Timed out reading run %s, retrying search once", run_id)
            result = self._request("POST", path, query, timeout=30)
        if result.get("timed_out") or result["_shards"]["failed"]:
            raise IndexUnavailable("Elasticsearch вернул неполную выдачу.")
        return result["hits"]["hits"]
