from datetime import datetime, timezone
from collections.abc import Iterator
import logging
from typing import Protocol

from ingestion.domain import Capture, Document, Observation, Original


class Archive(Protocol):
    def put(self, original: Original) -> None: ...
    def stage(self, capture: Capture) -> str: ...
    def pending(self) -> Iterator[str]: ...
    def load(self, key: str) -> Capture | None: ...
    def acknowledge(self, key: str) -> None: ...


class Registry(Protocol):
    def record(self, observation: Observation, received: datetime) -> None: ...


class Ingest:
    def __init__(self, archive: Archive, registry: Registry):
        self.archive = archive
        self.registry = registry

    def save(self, document: Document) -> Observation:
        capture = Capture(document, datetime.now(timezone.utc))
        key = self.archive.stage(capture)
        return self._publish(key, capture)

    def _publish(self, key: str, capture: Capture) -> Observation:
        document = capture.document
        if document.card is not None:
            self.archive.put(document.card)
        self.archive.put(document.file)
        observation = Observation.from_document(document)
        self.registry.record(observation, capture.received_at)
        self.archive.acknowledge(key)
        return observation

    def recover_pending(self) -> int:
        restored = failed = 0
        for key in self.archive.pending():
            try:
                capture = self.archive.load(key)
                if capture is not None:
                    self._publish(key, capture)
                    restored += 1
            except Exception:
                logging.getLogger(__name__).exception("Could not recover staged capture %s", key)
                failed += 1
        if failed:
            raise RuntimeError(f"Failed to recover {failed} staged captures; restored {restored}")
        return restored
