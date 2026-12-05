"""Exercise natural-language extraction, MCP candidate search and source-backed citations."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import requests

from agent.adapters import GrammarExtractor, ScopeSearch, read_knowledge
from agent.mcp_corpus import CorpusClient, CorpusSnapshot
from agent.usecases import Analyzer
from ingestion.search import CorpusSearch


def pages():
    cases = (("Инструкция по проверке насоса", "Контроль проводить не реже одного раза в 18 месяцев.", 2),
             ("Регламент проверки насоса", "Контроль проводить каждые 24 месяца.", 4))
    for pos, (title, text, page) in enumerate(cases, 1):
        key = sha256(text.encode()).hexdigest()
        yield dict(id=key, fragment_id=key, edition_id=key, edition_key="1", doc_id=f"TEST-{pos}",
                   namespace="qa", address={"page": page}, locator_key=f"page:{page}", artifact_sha=key,
                   parser_version="test", source_filename=f"sample-{pos}.pdf", s3_bucket="test",
                   s3_key=f"sample-{pos}.pdf", source_url="", record_source="qa", language_code="ru",
                   latest_observed=True, observed_at="2026-01-01", title=title, text=text)


@contextmanager
def temporary_evidence(rows):
    # Use the local Compose admin solely to create a disposable database for this fixture.
    name = "mcp_analysis_" + uuid4().hex
    dsn = os.getenv("CORPUS_TEST_ADMIN_DSN", "postgresql://registry:local-demo@127.0.0.1:15432/registry")
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(dsn, dbname=name) as db:
                db.execute("CREATE SCHEMA corpus")
                db.execute("""CREATE TABLE corpus.mcp_fragments(fragment_hk bytea, artifact_sha bytea,
                              parser_version text, locator_key text, address jsonb, source_text text)""")
                for row in rows:
                    key = bytes.fromhex(row["id"])
                    db.execute("INSERT INTO corpus.mcp_fragments VALUES (%s,%s,%s,%s,%s,%s)",
                               (key, key, row["parser_version"], row["locator_key"], Jsonb(row["address"]), row["text"]))
                db.execute("GRANT USAGE ON SCHEMA corpus TO corpus_mcp")
                db.execute("GRANT SELECT ON corpus.mcp_fragments TO corpus_mcp")
            with patch.dict(os.environ, {"CORPUS_MCP_PG_DATABASE": name}):
                yield
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def main():
    rows = list(pages())
    endpoint = os.getenv("CORPUS_WRITER_URL", "http://127.0.0.1:19200")
    alias = "aviation-corpus-check"
    for name in (alias, alias + "-previous"):
        assert requests.get(f"{endpoint}/_alias/{name}", timeout=5).status_code == 404, "test alias in use"
    with temporary_evidence(rows), patch.dict(os.environ, {"CORPUS_MCP_ALIAS": alias}):
        CorpusSearch(endpoint, alias).publish(rows)
        handle = requests.get(f"{endpoint}/_alias/{alias}", timeout=5)
        handle.raise_for_status()
        generation, = handle.json()
        try:
            knowledge = read_knowledge(Path(__file__).resolve().parents[2] / "docs/agent")
            with CorpusClient() as client:
                source = CorpusSnapshot(client)
                with patch.object(client, "call", wraps=client.call) as calls:
                    run = Analyzer(knowledge, GrammarExtractor(), source.candidates).analyze(source)
                searches = [call for call in calls.call_args_list if call.args == ("search_fragments",)]
                assert searches and searches[0].kwargs["snapshot"] == generation
                assert searches[0].kwargs["query"] == rows[0]["text"]
                instruction, = (c for c in run.claims.values() if c.kind == "instruction")
                assert (instruction.amount, instruction.operator) == ("18", "le")
                assert run.findings() == Analyzer(knowledge, GrammarExtractor(), ScopeSearch).analyze(source).findings()
            cli = subprocess.run([sys.executable, "-m", "agent", "corpus-analyze"], capture_output=True,
                                 text=True, check=True)
            finding, = json.loads(cli.stdout)["findings"]
            assert finding["verdict"] == "conflict", finding
            citations = {e["section_id"]: e for e in finding["evidence"]}
            for row in rows:
                evidence = citations[row["id"]]
                assert evidence["quote"] == row["text"]
                assert evidence["source"]["address"] == row["address"]
                assert evidence["source"]["artifact_sha"] == row["artifact_sha"]
            print(json.dumps({"candidate_calls": len(searches), "verdict": finding["verdict"],
                              "citations": len(citations), "pages": [r["address"]["page"] for r in rows]}))
        finally:
            requests.delete(f"{endpoint}/{generation}", timeout=10).raise_for_status()


if __name__ == "__main__":
    main()
