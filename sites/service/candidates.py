from collections import defaultdict
from uuid import UUID

from agent.domain import Address, Claim
from agent.ports import Snapshot

from .usecases import MaterialSearch


class IndexedCandidates:
    """Read candidate addresses for reanalysis of an already indexed snapshot."""

    def __init__(self, search: MaterialSearch, run_id: UUID, snapshot: Snapshot):
        self.search_index = search
        self.run_id = run_id
        self.sources = defaultdict(list)
        for entry in snapshot.manifest():
            address = entry.address
            key = (address.doc_id, address.section_id, entry.source_version or entry.version, entry.source_file)
            self.sources[key].append(address)

    def search(self, instruction: Claim) -> tuple[Address, ...]:
        query = " ".join(part for part in (instruction.object_id, instruction.variant, instruction.quote) if part)
        if not query.strip():
            return ()
        addresses = []
        for hit in self.search_index.search(self.run_id, query):
            key = (hit["doc_id"], hit["section_id"], hit["version"], hit["source_file"])
            addresses.extend(a for a in self.sources.get(key, ()) if a not in addresses)
        return tuple(addresses)
