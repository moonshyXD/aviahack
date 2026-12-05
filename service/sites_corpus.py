"""Read one immutable sites publication and its content-addressed originals."""
import json
import re
from functools import cached_property
from hashlib import sha256
from urllib.error import URLError
from urllib.request import Request, urlopen

from botocore.exceptions import BotoCoreError, ClientError

from .domain import Invalid, Source, Unavailable, filename


class SitesCorpus:
    alias = "aviation-corpus-fragments"
    byte_limit = 48 * 1024**2

    def __init__(self, search_url, s3, bucket, search_publication=None):
        if search_publication is not None and not re.fullmatch(self.alias + "-[0-9a-f]{32}", search_publication):
            raise ValueError("Invalid SITES_SEARCH_PUBLICATION")
        self.search_url = search_url.rstrip("/")
        self.s3 = s3
        self.bucket = bucket
        self.search_publication = search_publication

    def _query(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(self.search_url + path, data=data, headers={"Content-Type": "application/json"})
        try:
            # The first aggregation over a cold publication must load ES doc values.
            with urlopen(req, timeout=30 if body is not None else 8) as response:
                return json.load(response)
        except (URLError, OSError, ValueError) as error:
            raise Unavailable("Не удалось прочитать публикацию sites.") from error

    def publication(self):
        names = list(self._query("/_alias/" + self.alias))
        if len(names) != 1 or not re.fullmatch(self.alias + "-[0-9a-f]{32}", names[0]):
            raise Unavailable("В sites нет однозначной текущей публикации.")
        return names[0]

    @cached_property
    def retrieval(self):
        from corpus_mcp.catalog import Publications
        from corpus_mcp.ranking import Retrieval
        return Retrieval(Publications(self.search_url, self.alias, None))

    def search(self, query):
        import requests
        from corpus_mcp.production import VARIANT

        publication = self.search_publication or self.publication()
        try:
            keys = self.retrieval.search_ids(publication, query, 10, variant=VARIANT,
                                             latest_only=self.search_publication is None)
            rows = self.retrieval.catalog.query(publication, {
                "size": len(keys), "query": {"ids": {"values": keys}},
                "_source": ["doc_id", "edition_key", "locator_key", "address", "source_filename", "source_url",
                            "latest_observed", "observed_at", "text"],
            }) if keys else []
        except (ValueError, RuntimeError, OSError, requests.RequestException) as error:
            raise Unavailable("Поиск по текущей публикации реестра недоступен.") from error
        by_id = {row["_id"]: row["_source"] for row in rows}
        if set(by_id) != set(keys):
            raise Unavailable("Исходные страницы публикации изменились. Повторите поиск.")
        return {"publication": publication, "variant": VARIANT, "items": [by_id[key] for key in keys]}

    def originals(self, publication):
        composite = {"size": 64, "sources": [
            {"name": {"terms": {"field": "source_filename"}}}, {"sha": {"terms": {"field": "artifact_sha"}}}]}
        sources = []
        while True:
            result = self._query("/" + publication + "/_search", {
                "size": 0, "query": {"term": {"latest_observed": True}},
                "aggs": {"files": {"composite": composite, "aggs": {"latest": {"top_hits": {
                    "size": 1, "sort": [{"observed_at": "desc"}],
                    "_source": ["title", "source_url", "observed_at", "s3_bucket", "s3_key"]}}}}}})
            if result.get("timed_out") or result["_shards"]["failed"]:
                raise Unavailable("Поисковый индекс sites вернул неполную публикацию.")
            page = result["aggregations"]["files"]
            sources.extend(self._original(item) for item in page["buckets"])
            if not page["buckets"] or "after_key" not in page:
                break
            composite["after"] = page["after_key"]
        if not sources:
            raise Unavailable("В опубликованном снимке нет документов с текстом.")
        return tuple(sources)

    def _original(self, item):
        try:
            name = filename(item["key"]["name"])
        except Invalid as error:
            raise Unavailable("В публикации sites есть неподдерживаемый тип или имя файла.") from error
        digest = item["key"]["sha"]
        row = item["latest"]["hits"]["hits"][0]["_source"]
        if row["s3_bucket"] != self.bucket:
            raise Unavailable("Бакет оригинала расходится с манифестом sites.")
        key = row["s3_key"]
        data = self.read_original(key, digest)
        return Source(name, data, row.get("source_url"), row.get("observed_at"), row.get("title") or name, key)

    def read_original(self, key, digest, limit=None):
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or not re.fullmatch(
                r"originals/sha256/" + digest + r"\.(?:pdf|txt|docx)", key):
            raise Unavailable("Адрес оригинала расходится с манифестом sites.")
        limit = self.byte_limit if limit is None else limit
        try:
            response = self.s3.get_object(Bucket=self.bucket, Key=key)
            with response["Body"] as stream:
                if response["ContentLength"] > limit:
                    raise Unavailable("Оригинал превышает доступный размер.")
                data = stream.read(limit + 1)
        except (ClientError, BotoCoreError, OSError) as error:
            raise Unavailable("Не удалось получить оригинал из хранилища sites.") from error
        if not data or len(data) > limit or sha256(data).hexdigest() != digest:
            raise Unavailable("Оригинал не прошёл проверку SHA-256.")
        return data
