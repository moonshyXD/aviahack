from collections.abc import Callable, Iterable
from typing import Protocol

from ingestion.domain import Document, Edition, Fragment, Observation, Original, SourceEvent


class CaptureStore(Protocol):
    def already_loaded(self, event: SourceEvent) -> bool: ...
    def store(self, event: SourceEvent, doc: Document, version: Edition | None,
              parser: str, parts: list[Fragment]) -> None: ...


def load_events(store: CaptureStore, events: Iterable[SourceEvent], originals: Callable[[Observation], Document],
                parse: Callable[[Original], tuple[str, list[Fragment]]],
                identify: Callable[[Document, list[Fragment]], Edition]) -> int:
    loaded = 0
    for event in events:
        if store.already_loaded(event):
            continue
        document = originals(event.observation)
        if document.source == "easa-catalog":
            store.store(event, document, None, "", [])
        else:
            parser, fragments = parse(document.file)
            store.store(event, document, identify(document, fragments), parser, fragments)
        loaded += 1
    return loaded
