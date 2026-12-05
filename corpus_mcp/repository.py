import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


class EvidenceRepository:
    def __init__(self):
        password = os.environ.get("CORPUS_MCP_PASSWORD")
        if not password:
            settings = Path(__file__).resolve().parents[1] / ".env.corpus-reader"
            password = dict(line.split("=", 1) for line in settings.read_text().splitlines())["CORPUS_MCP_PASSWORD"]
        self.conn = psycopg.connect(host=os.getenv("CORPUS_MCP_PG_HOST", "127.0.0.1"),
                                    port=os.getenv("CORPUS_PG_PORT", "15432"), dbname=os.getenv("CORPUS_MCP_PG_DATABASE", "registry"),
                                    user="corpus_mcp", password=password, connect_timeout=5,
                                    autocommit=True, row_factory=dict_row)

    def read(self, record):
        row = self.conn.execute("""SELECT address, source_text FROM corpus.mcp_fragments
            WHERE fragment_hk=decode(%s,'hex') AND artifact_sha=decode(%s,'hex')
              AND parser_version=%s AND locator_key=%s""",
            (record["fragment_id"], record["artifact_sha"], record["parser_version"], record["locator_key"])).fetchone()
        if not row or row["address"] != record["address"]:
            raise ValueError("Published evidence is unavailable in PostgreSQL")
        return row["source_text"]
