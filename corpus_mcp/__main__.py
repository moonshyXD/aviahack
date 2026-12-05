from functools import lru_cache
import os
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .catalog import Publications
from .ranking import Retrieval
from .repository import EvidenceRepository

server = FastMCP("aviation-corpus", log_level="WARNING")
readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


@lru_cache(maxsize=1)
def platform():
    catalog = Publications(os.getenv("CORPUS_MCP_SEARCH_URL", "http://127.0.0.1:19201"),
                           os.getenv("CORPUS_MCP_ALIAS", "aviation-corpus-fragments"), EvidenceRepository())
    return catalog, Retrieval(catalog)


@server.tool(annotations=readonly)
def open_snapshot() -> dict[str, Any]:
    """Open the current published corpus and return its exact fragment addresses."""
    return platform()[0].open()


@server.tool(annotations=readonly)
def read_fragment(snapshot: str, fragment: str) -> dict[str, Any]:
    """Read the exact PostgreSQL text and original source address for a published search hit."""
    return platform()[0].read(snapshot, fragment)


@server.tool(annotations=readonly)
def read_original(snapshot: str, fragment: str, locator: str | None = None) -> dict[str, Any]:
    """Read the S3 original at its published locator, or another page/line/paragraph in the same file."""
    from .originals import read_original as read_s3
    row = platform()[0].members(snapshot).get(fragment)
    if row is None:
        raise ValueError("Fragment does not belong to this snapshot")
    return dict(snapshot=snapshot, **read_s3(row, locator))


@server.tool(annotations=readonly)
def search_fragments(snapshot: str, query: str, limit: int = 10, variant: str | None = None,
                     document: str | None = None) -> dict[str, Any]:
    """Find source pages within one snapshot. An exact address can be written as '2024-0053 page 1'."""
    return {"hits": platform()[1].search(snapshot, query, limit, variant, document)}


if __name__ == "__main__":
    server.run(transport="stdio")
