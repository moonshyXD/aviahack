"""Transfer an immutable sites publication, its dense vectors and original files."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from botocore.session import get_session
import requests

from corpus_mcp.production import DIMENSIONS, VECTOR_FIELD
from service.sites_corpus import SitesCorpus


def request(method, url, **kwargs):
    response = requests.request(method, url, timeout=(5, 120), **kwargs)
    response.raise_for_status()
    return response.json()


def original_key(row, bucket):
    digest = row["artifact_sha"]
    key = row["s3_key"]
    if (row["s3_bucket"] != bucket or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not re.fullmatch(r"originals/sha256/" + digest + r"\.(?:pdf|txt|docx)", key)):
        raise ValueError("Invalid original address in sites publication")
    return key


def export_snapshot(directory, search, store, bucket):
    corpus = SitesCorpus(search, store, bucket)
    name = corpus.publication()
    mapping = request("GET", f"{search}/{name}/_mapping")[name]["mappings"]
    vectors = [k for k, v in mapping["properties"].items() if v["type"] == "dense_vector"]
    if mapping["properties"][VECTOR_FIELD]["dims"] != DIMENSIONS:
        raise ValueError("Unexpected corpus vector dimensions")
    script_fields = {k: {"script": {"source": "doc[params.f].vectorValue", "params": {"f": k}}} for k in vectors}
    body = {"size": 200, "_source": True, "script_fields": script_fields, "track_total_hits": True,
            "sort": ["edition_id", "fragment_id", "record_source", "language_code"]}
    count = 0
    identifiers = set()
    originals = set()
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "fragments.ndjson").open("w") as out:
        while True:
            page = request("POST", f"{search}/{name}/_search", json=body)
            if page["timed_out"] or page["_shards"]["failed"]:
                raise RuntimeError("Incomplete source search")
            expected = page["hits"]["total"]["value"]
            hits = page["hits"]["hits"]
            if not hits:
                break
            for hit in hits:
                row = hit["_source"]
                key = original_key(row, bucket)
                if key not in originals:
                    data = corpus.read_original(key, row["artifact_sha"])
                    path = directory / key
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                    originals.add(key)
                for k in vectors:
                    row[k], = hit["fields"][k]
                identity = hit["_id"]
                if identity in identifiers:
                    raise RuntimeError("Duplicate fragment in sites publication")
                identifiers.add(identity)
                out.write(json.dumps([identity, row], ensure_ascii=False) + "\n")
                count += 1
            body["search_after"] = hits[-1]["sort"]
    if not count or count != expected:
        raise RuntimeError("Incomplete sites publication")
    fragments = (directory / "fragments.ndjson").read_bytes()
    manifest = dict(publication=name, bucket=bucket, count=count, originals=len(originals),
                    mapping=mapping, sha256=sha256(fragments).hexdigest())
    (directory / "manifest.json").write_text(json.dumps(manifest))
    print(name, count, "fragments,", len(originals), "originals")


def install_snapshot(directory, search, store, bucket):
    manifest = json.loads((directory / "manifest.json").read_text())
    name = manifest["publication"]
    if not re.fullmatch(SitesCorpus.alias + "-[0-9a-f]{32}", name) or bucket != manifest["bucket"]:
        raise ValueError("Invalid destination for sites publication")
    data = (directory / "fragments.ndjson").read_bytes()
    if sha256(data).hexdigest() != manifest["sha256"]:
        raise ValueError("Damaged fragments archive")
    rows = [json.loads(line) for line in data.splitlines()]
    originals = {original_key(row, bucket): row["artifact_sha"] for _, row in rows}
    if (len(rows) != manifest["count"] or len({i for i, _ in rows}) != len(rows)
            or not rows or len(originals) != manifest["originals"]):
        raise ValueError("Incomplete replica")
    for key, digest in originals.items():
        blob = (directory / key).read_bytes()
        if sha256(blob).hexdigest() != digest:
            raise ValueError("Original failed validation")
        store.put_object(Bucket=bucket, Key=key, Body=blob)
        with store.get_object(Bucket=bucket, Key=key)["Body"] as stream:
            if sha256(stream.read()).hexdigest() != digest:
                raise RuntimeError("Stored original failed validation")
    alias = SitesCorpus.alias
    response = requests.get(f"{search}/_alias/{alias}", timeout=15)
    if response.status_code != 404:
        response.raise_for_status()
    previous = [] if response.status_code == 404 else list(response.json())
    url = f"{search}/{name}"
    exists = requests.head(url, timeout=15)
    if exists.status_code == 404:
        request("PUT", url, json={"mappings": manifest["mapping"], "settings": {"number_of_replicas": 0}})
    else:
        exists.raise_for_status()
    if name not in previous:
        for start in range(0, len(rows), 100):
            batch = []
            for identity, row in rows[start:start + 100]:
                batch.extend([json.dumps({"index": {"_id": identity}}), json.dumps(row, ensure_ascii=False)])
            result = request("POST", url + "/_bulk", data=("\n".join(batch) + "\n").encode(),
                             headers={"Content-Type": "application/x-ndjson"})
            if result["errors"]:
                raise RuntimeError("Writing sites fragments failed")
        request("POST", url + "/_refresh")
    count = request("GET", url + "/_count")["count"]
    if count != len(rows):
        raise RuntimeError("Incomplete destination index")
    check = request("POST", url + "/_knn_search", json={
        "knn": {"field": VECTOR_FIELD, "query_vector": rows[0][1][VECTOR_FIELD], "k": 1, "num_candidates": 20},
        "_source": False})
    if not check["hits"]["hits"]:
        raise RuntimeError("Corpus vector search returned no fragments")
    if previous != [name]:
        actions = [{"remove": {"index": p, "alias": alias}} for p in previous if p != name]
        actions.append({"add": {"index": name, "alias": alias}})
        request("POST", search + "/_aliases", json={"actions": actions})
    print(name, count, "fragments,", len(originals), "verified originals")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["export", "install"])
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    client = get_session().create_client("s3", endpoint_url=os.environ["SITES_S3_URL"], region_name="us-east-1")
    operation = export_snapshot if args.command == "export" else install_snapshot
    operation(args.directory, os.environ["CORPUS_ADMIN_SEARCH_URL"].rstrip("/"), client, os.environ["SITES_BUCKET"])
