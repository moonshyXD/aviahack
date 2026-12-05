from dataclasses import asdict
from datetime import datetime
from io import BytesIO
import json
from zipfile import ZIP_STORED, ZipFile

from ingestion.domain import Capture, Document, Observation, Original
from ingestion.files import MAX_FILE_BYTES


MAX_MANIFEST_BYTES = 65536
MAX_CAPTURE_BYTES = 2 * MAX_FILE_BYTES + MAX_MANIFEST_BYTES + 2048


def pack(capture: Capture) -> bytes:
    document = capture.document
    manifest = {
        "version": 1, "received_at": capture.received_at.isoformat(),
        "observation": asdict(Observation.from_document(document)),
    }
    encoded = json.dumps(manifest, ensure_ascii=False).encode()
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise ValueError("Source record exceeds the staged manifest limit")
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_STORED) as archive:
        archive.writestr("manifest.json", encoded)
        archive.writestr("file", document.file.data)
        if document.card is not None:
            archive.writestr("card", document.card.data)
    return buffer.getvalue()


def read_part(archive: ZipFile, name: str, limit: int) -> bytes:
    info = archive.getinfo(name)
    if info.compress_type != ZIP_STORED or info.file_size > limit:
        raise ValueError(f"Invalid staged capture part: {name}")
    return archive.read(info)


def unpack(body: bytes) -> Capture:
    with ZipFile(BytesIO(body)) as archive:
        manifest = json.loads(read_part(archive, "manifest.json", MAX_MANIFEST_BYTES))
        if manifest["version"] != 1:
            raise ValueError("Unsupported staged capture version")
        observed = Observation(**manifest["observation"])
        received = datetime.fromisoformat(manifest["received_at"])
        if received.utcoffset() is None:
            raise ValueError("Staged capture has no UTC offset")
        file = Original(read_part(archive, "file", MAX_FILE_BYTES))
        card = Original(read_part(archive, "card", MAX_FILE_BYTES)) if observed.card_key is not None else None
    document = Document(
        source=observed.source, reference=observed.reference, filename=observed.filename,
        file=file, number=observed.number, title=observed.title, file_url=observed.file_url,
        card=card, card_url=observed.card_url, downloaded_at=observed.downloaded_at,
    )
    if Observation.from_document(document) != observed:
        raise ValueError("Staged bytes do not match their source record")
    return Capture(document, received)
