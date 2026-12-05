"""Read the five required originals from the live stack and optionally compare the publisher."""

import argparse
from hashlib import sha256
import json
import os

from bs4 import BeautifulSoup
import psycopg
from psycopg.rows import dict_row
import requests

from ingestion.easa_ids import STARTER
from ingestion.runtime import archive


def verify(check_publisher: bool) -> dict:
    storage = archive()
    result = {}
    with psycopg.connect(os.environ["CORPUS_DATABASE_URL"], row_factory=dict_row) as conn:
        rows = conn.execute(
            """SELECT DISTINCT ON (number) * FROM corpus.observations
               WHERE source = 'easa' AND number = ANY(%s)
               ORDER BY number, last_received_at DESC""", (list(STARTER),),
        ).fetchall()
    assert {row["number"] for row in rows} == set(STARTER)
    for row in rows:
        contents = {}
        for kind in ("file", "card"):
            obj = storage.client.get_object(Bucket=storage.bucket, Key=row[f"{kind}_key"])
            with obj["Body"] as body:
                data = body.read()
            assert sha256(data).hexdigest() == row[f"{kind}_sha256"] == obj["Metadata"]["sha256"]
            contents[kind] = data
            if kind == "file":
                result[row["number"]] = {
                    "sha256": row["file_sha256"], "bytes": len(data),
                    "s3_last_modified": obj["LastModified"].isoformat(), "title": row["title"],
                }
        assert contents["file"].startswith(b"%PDF-") and b"%%EOF" in contents["file"][-65536:]
        assert row["file_url"] in [link.get("href") for link in BeautifulSoup(contents["card"], "html.parser").select("a[href]")]
        assert row["card_url"].endswith("/ad/" + row["number"]) and row["title"] and row["first_received_at"]
        if check_publisher:
            response = requests.get(row["file_url"], timeout=(6, 40))
            response.raise_for_status()
            assert response.content == contents["file"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--publisher", action="store_true")
    print(json.dumps(verify(parser.parse_args().publisher), ensure_ascii=False, indent=2))
