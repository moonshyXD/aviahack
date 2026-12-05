import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .domain import IndexUnavailable


class Elasticsearch:
    def __init__(self, endpoint: str):
        self.endpoint = endpoint.rstrip("/")

    def _request(self, method, path, body=None, ndjson=False):
        data = body if ndjson else json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/x-ndjson" if ndjson else "application/json"}
        request = Request(self.endpoint + path, method=method, data=data, headers=headers)
        try:
            with urlopen(request, timeout=10) as response:
                return json.load(response)
        except HTTPError as error:
            try:
                reason = json.loads(error.read()).get("error", {}).get("type")
            except (ValueError, AttributeError):
                reason = None
            if method == "PUT" and reason == "resource_already_exists_exception":
                return None
            raise IndexUnavailable(f"Elasticsearch вернул HTTP {error.code}.") from error
        except (URLError, OSError, ValueError) as error:
            raise IndexUnavailable("Нет ответа Elasticsearch. Можно повторить синхронизацию.") from error

    def write(self, run_id, materials):
        index = f"/trout-{run_id}"
        properties = {key: {"type": "keyword"} for key in ("source_file", "section_id", "doc_id", "version")}
        properties["text"] = {"type": "text", "analyzer": "russian"}
        self._request("PUT", index, {"settings": {"number_of_replicas": 0},
                                    "mappings": {"properties": properties}})
        for offset in range(0, len(materials), 200):
            lines = []
            for number, item in enumerate(materials[offset:offset + 200], start=offset):
                lines.append(json.dumps({"index": {"_id": str(number)}}))
                lines.append(json.dumps(item, ensure_ascii=False))
            result = self._request("POST", index + "/_bulk", ("\n".join(lines) + "\n").encode(), ndjson=True)
            if result.get("errors") is not False:
                raise IndexUnavailable("Elasticsearch не принял часть материалов.")
        refresh = self._request("POST", index + "/_refresh")
        if refresh["_shards"]["failed"]:
            raise IndexUnavailable("Elasticsearch не подтвердил обновление индекса.")

    def search(self, run_id, query):
        body = {"size": 50, "query": {"match": {"text": query}}}
        result = self._request("POST", f"/trout-{run_id}/_search?allow_partial_search_results=false", body)
        if result.get("timed_out") or result["_shards"]["failed"]:
            raise IndexUnavailable("Elasticsearch вернул неполную выдачу.")
        return [item["_source"] for item in result["hits"]["hits"]]
