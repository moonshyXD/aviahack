import os
from pathlib import Path

import boto3
from botocore.config import Config
import requests

from ingestion import easa, manual
from ingestion.easa_ids import PROJECT_DOCUMENT, STARTER
from ingestion.repository import PostgresRegistry
from ingestion.s3 import S3Archive
from ingestion.usecases import Ingest


def archive() -> S3Archive:
    client = boto3.client(
        "s3", endpoint_url=os.environ["CORPUS_S3_ENDPOINT"], region_name="us-east-1",
        config=Config(
            signature_version="s3v4", connect_timeout=5, read_timeout=35,
            retries={"mode": "standard", "total_max_attempts": 4}, s3={"addressing_style": "path"},
        ),
    )
    return S3Archive(client, os.environ["CORPUS_BUCKET"])


def ingestion() -> Ingest:
    return Ingest(archive(), PostgresRegistry(os.environ["CORPUS_DATABASE_URL"]))


def publisher_session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = "Aviahack-public-document-archive/1.0"
    return session


def save_directive(number: str) -> None:
    with publisher_session() as session:
        document = easa.fetch_directive(session, number)
    ingestion().save(document)


def catalog_numbers(page: int) -> list[str]:
    with publisher_session() as session:
        snapshot, numbers = easa.fetch_catalog(session, page)
    ingestion().save(snapshot)
    return [number for number in numbers if number not in (*STARTER, PROJECT_DOCUMENT)]


def inbox() -> Path:
    return Path(os.environ["CORPUS_MANUAL_DIR"])


def save_manual(filename: str) -> None:
    ingestion().save(manual.read_document(inbox(), filename))


def collect_directive(run_id: str, number: str) -> None:
    with publisher_session() as session:
        archive().collect(run_id, "easa:" + number, lambda: easa.fetch_directive(session, number))


def collect_catalog(run_id: str, page: int) -> list[str]:
    store = archive()
    with publisher_session() as session:
        event = store.collect(run_id, f"catalog:{page}", lambda: easa.fetch_catalog(session, page)[0])
    numbers = easa.numbers_in_catalog(store.originals(event.observation))
    return [number for number in numbers if number not in (*STARTER, PROJECT_DOCUMENT)]


def collect_manual(run_id: str, filename: str) -> None:
    archive().collect(run_id, "manual:" + filename, lambda: manual.read_document(inbox(), filename))


def update_vault(run_id: str) -> int:
    from itertools import chain
    import psycopg
    from psycopg.rows import dict_row
    from ingestion import fragments
    from ingestion.publication import load_events
    from ingestion.s3 import run_prefix
    from ingestion.vault import Vault

    store = archive()
    with psycopg.connect(os.environ["CORPUS_DATABASE_URL"], row_factory=dict_row) as conn:
        vault = Vault(conn, store.bucket)
        events = chain(vault.legacy_events(), store.events("legacy-pending/"), store.events(run_prefix(run_id)))
        loaded = load_events(vault, events, store.originals, fragments.document_fragments, fragments.edition)
        vault.backfill_references()
        return loaded


def update_search() -> int:
    from ingestion.search import CorpusSearch
    from ingestion.vault import search_materials

    from corpus_mcp.models import with_vectors
    from corpus_mcp.production import VECTOR_FIELD

    materials = search_materials(os.environ["CORPUS_DATABASE_URL"])
    fields = (VECTOR_FIELD,)
    return CorpusSearch(os.environ["CORPUS_SEARCH_URL"]).publish(with_vectors(materials, fields), fields)
