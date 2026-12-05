from contextlib import ExitStack, asynccontextmanager
from datetime import date
import os
import sys

from anyio.from_thread import start_blocking_portal
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .adapters import ScopeSearch, digest
from .document_input import DOCUMENT_TYPES, TITLE, DocumentSection
from .domain import Address
from .ports import Entry


@asynccontextmanager
async def remote_session():
    allowed = ("CORPUS_MCP_PASSWORD", "CORPUS_MCP_SEARCH_URL", "CORPUS_MCP_ALIAS", "CORPUS_PG_PORT",
               "CORPUS_MCP_PG_HOST", "CORPUS_MCP_PG_DATABASE", "CORPUS_MODELS_DIR", "CORPUS_MODEL_THREADS",
               "SITES_S3_URL", "SITES_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    params = StdioServerParameters(command=sys.executable, args=["-m", "corpus_mcp"], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


class CorpusClient:
    def __enter__(self):
        self.stack = ExitStack()
        try:
            self.portal = self.stack.enter_context(start_blocking_portal())
            self.session = self.stack.enter_context(self.portal.wrap_async_context_manager(remote_session()))
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *exc):
        self.stack.close()

    def call(self, name, **arguments):
        reply = self.portal.call(self.session.call_tool, name, arguments)
        if reply.isError:
            raise ValueError(reply.content[0].text)
        if not isinstance(reply.structuredContent, dict):
            raise ValueError("Missing structured MCP response")
        return reply.structuredContent


class CorpusSnapshot:
    def __init__(self, client, analysis_date=None):
        data = client.call("open_snapshot")
        self.client = client
        self.snapshot = data["snapshot"]
        self.analysis_date = analysis_date or date.today().isoformat()
        self.rows = {r["id"]: r for r in data["fragments"] if r["latest_observed"]}
        self.entries = {}
        self.documents = {}
        self.warnings = ()
        for key, row in self.rows.items():
            doc = f"{row['namespace']}/{row['doc_id']}@{row['edition_key']}"
            address = Address(doc, key)
            self.entries[address] = Entry(address, row["edition_key"],
                                          digest([row["text_sha256"], row["title"], row["source_filename"]]),
                                          source_file=row["source_filename"])
            self.documents[doc] = {"doc_id": row["doc_id"], "version": row["edition_key"], "source_file": row["source_filename"]}

    def manifest(self):
        return tuple(self.entries.values())

    def read(self, address):
        entry = self.entries[address]
        row = self.client.call("read_fragment", snapshot=self.snapshot, fragment=address.section_id)
        heading = row["title"] or ""
        title = TITLE.match(heading)
        role, priority = DOCUMENT_TYPES[title["kind"].casefold()] if title else ("", 0)
        return DocumentSection(entry, row["text"], role=role, object_id="", variant="", priority=priority,
                               basis="", heading=heading)

    def locate(self, fragment):
        row = self.rows[fragment]
        return {key: row[key] for key in ("doc_id", "edition_key", "address", "artifact_sha", "s3_bucket", "s3_key")}

    def original(self, fragment, locator=None):
        return self.client.call("read_original", snapshot=self.snapshot, fragment=fragment, locator=locator)

    def candidates(self, claims):
        scope = ScopeSearch(claims)
        source = self

        class Search:
            def search(self, instruction):
                hits = source.client.call("search_fragments", snapshot=source.snapshot, query=instruction.quote[:1000])["hits"] if instruction.quote else ()
                wanted = {r["id"] for r in hits}
                return tuple(dict.fromkeys((*scope.search(instruction), *(a for a in source.entries if a.section_id in wanted))))
        return Search()
