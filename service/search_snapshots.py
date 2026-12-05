"""Identity and interprocess construction of immutable, derived search indices."""
from hashlib import sha256
import json
from uuid import uuid4

from .domain import IndexUnavailable


# Bump when mappings, text preparation, or embedding inference semantics change.
INDEX_FORMAT = "sections-bge-m3-v1"
INDEX_FIELDS = ("source_file", "doc_id", "version", "section_id", "text", "collection")


def snapshot_key(materials, model_revision, scope):
    sections = sorted(tuple(row[field] for field in INDEX_FIELDS) for row in materials)
    encoded = json.dumps([INDEX_FORMAT, model_revision, scope, sections], ensure_ascii=False, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


def acquire(registry, index, fingerprint, build, *, preview=False):
    """Only ready generations are visible. A new generation always gets a private physical name."""
    with registry.snapshot_lock(fingerprint) as slot:
        previous = slot.current()
        if previous and previous["ready"]:
            generation = previous["index_id"]
            try:
                present = index.present(generation, fingerprint)
            except IndexUnavailable as error:
                slot.record_probe(generation, str(error))
                raise
            if present:
                if previous["probe_error"]:
                    slot.record_probe(generation, None)
                return str(generation), True
            if preview:
                slot.record_probe(generation, "Поисковый снимок ожидает восстановления.")
        if preview:
            return None
        if previous and not previous["ready"]:
            index.remove(previous["index_id"])
        generation = uuid4()
        slot.reserve(generation)
        try:
            build(generation)
            index.mark_snapshot_ready(generation, fingerprint)
        except Exception:
            # Publication has not started. The pending reservation also survives an interrupted cleanup.
            index.discard(generation)
            raise
        # A lost acknowledgement here may mean PostgreSQL committed. Never delete on this path.
        slot.publish(generation)
        return str(generation), False


def active_index(registry, retrieval, run_id):
    fingerprint = retrieval.get("snapshot_key")
    if fingerprint:
        generation = registry.snapshot_generation(fingerprint)
        if generation is None:
            raise IndexUnavailable("Поисковый снимок ожидает восстановления.")
        return generation
    # Older failed preparations could record a staging UUID while /sync wrote at the run UUID.
    if retrieval.get("index_binding_version") == 1:
        return retrieval["index_id"]
    return run_id
