import hashlib
import re

import requests


FIELDS = ("edition_id", "doc_id", "namespace", "edition_key", "fragment_id", "artifact_sha",
          "parser_version", "locator_key", "address", "source_filename", "s3_bucket", "s3_key",
          "source_url", "record_source", "language_code", "title", "latest_observed", "observed_at")


class Publications:
    def __init__(self, endpoint, alias, repository):
        if alias not in {"aviation-corpus-fragments", "aviation-corpus-benchmark", "aviation-corpus-check"}:
            raise ValueError("Invalid publication alias")
        self.endpoint = endpoint.rstrip("/")
        self.alias = alias
        self.repository = repository
        self.http = requests.Session()
        self.snapshots = {}

    def query(self, generation, body):
        result = self.http.post(f"{self.endpoint}/{generation}/_search", json=body, timeout=(5, 45))
        if result.status_code == 404:
            self.snapshots.pop(generation, None)
            raise ValueError("Snapshot expired. Open a new snapshot.")
        result.raise_for_status()
        data = result.json()
        if data.get("timed_out") or data["_shards"]["failed"]:
            raise ValueError("Incomplete search response")
        return data["hits"]["hits"]

    def open(self):
        handle = self.http.get(f"{self.endpoint}/_alias/{self.alias}", timeout=10)
        handle.raise_for_status()
        names = list(handle.json())
        if len(names) != 1 or not re.fullmatch(re.escape(self.alias) + "-[0-9a-f]{32}", names[0]):
            raise ValueError("Ambiguous physical publication")
        generation = names[0]
        if generation not in self.snapshots:
            records = {}
            body = {"size": 200, "_source": [*FIELDS, "text"], "sort": ["edition_id", "fragment_id", "record_source", "language_code"]}
            while hits := self.query(generation, body):
                for hit in hits:
                    row = hit["_source"]
                    row["text_sha256"] = hashlib.sha256(row.pop("text").encode()).hexdigest()
                    records[hit["_id"]] = dict(id=hit["_id"], **row)
                body["search_after"] = hits[-1]["sort"]
            if len(self.snapshots) >= 4:
                self.snapshots.pop(next(iter(self.snapshots)))
            self.snapshots[generation] = records
        return {"snapshot": generation, "fragments": list(self.snapshots[generation].values())}

    def members(self, generation):
        if generation not in self.snapshots:
            raise ValueError("Unknown or expired snapshot. Open a new snapshot.")
        return self.snapshots[generation]

    def read(self, generation, key):
        record = self.members(generation).get(key)
        if record is None:
            raise ValueError("Fragment does not belong to this snapshot")
        if not self.query(generation, {"size": 1, "_source": False, "query": {"ids": {"values": [key]}}}):
            raise ValueError("Fragment missing from physical publication")
        text = self.repository.read(record)
        if hashlib.sha256(text.encode()).hexdigest() != record["text_sha256"]:
            raise ValueError("Published text and evidence differ")
        return dict(**record, text=text)
