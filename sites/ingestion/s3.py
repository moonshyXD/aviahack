from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from uuid import uuid4

from botocore.exceptions import ClientError

from ingestion.domain import Capture, Document, Observation, Original, SourceEvent
from ingestion.files import MAX_FILE_BYTES
from ingestion.staging import MAX_CAPTURE_BYTES, MAX_MANIFEST_BYTES, pack, unpack


class S3Archive:
    def __init__(self, client, bucket: str):
        self.client = client
        self.bucket = bucket

    def stage(self, capture: Capture) -> str:
        key = f"pending/{uuid4().hex}.zip"
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=pack(capture), ContentType="application/zip", IfNoneMatch="*",
        )
        return key

    def pending(self) -> Iterator[str]:
        pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix="pending/", Delimiter="/")
        for page in pages:
            for entry in page.get("Contents", []):
                yield entry["Key"]

    def load(self, key: str) -> Capture | None:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            if error.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise
        with response["Body"] as body:
            if response["ContentLength"] > MAX_CAPTURE_BYTES:
                raise ValueError("Staged capture exceeds the size limit")
            return unpack(body.read())

    def acknowledge(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def put(self, original: Original) -> None:
        self.put_once(original.key, original.data, original.content_type, {"sha256": original.digest})

    def read(self, key: str, limit: int) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        with response["Body"] as body:
            if response["ContentLength"] > limit:
                raise ValueError(f"Oversized archive object: {key}")
            return body.read()

    def originals(self, observation: Observation) -> Document:
        def original(key: str, digest: str) -> Original:
            value = Original(self.read(key, MAX_FILE_BYTES))
            if value.key != key or value.digest != digest:
                raise ValueError(f"Original does not match the registry: {key}")
            return value

        values = asdict(observation)
        file = original(values.pop("file_key"), values.pop("file_sha256"))
        card_key, card_sha = values.pop("card_key"), values.pop("card_sha256")
        card = original(card_key, card_sha) if card_key else None
        return Document(file=file, card=card, **values)

    def put_once(self, key: str, data: bytes, content_type: str, metadata: dict | None = None) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data,
                                   ContentType=content_type, Metadata=metadata or {}, IfNoneMatch="*")
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise

    def receipt(self, key: str) -> SourceEvent | None:
        try:
            fields = json.loads(self.read(key, MAX_MANIFEST_BYTES))
        except ClientError as error:
            if error.response["Error"]["Code"] != "NoSuchKey":
                raise
            return None
        received = datetime.fromisoformat(fields["received_at"])
        if received.utcoffset() is None or fields["event_key"] != key:
            raise ValueError(f"Invalid event receipt: {key}")
        return SourceEvent(key, Observation(**fields["observation"]), received)

    def finish_capture(self, key: str, capture: Capture) -> SourceEvent:
        document = capture.document
        self.put(document.file)
        if document.card is not None:
            self.put(document.card)
        expected = SourceEvent(key, Observation.from_document(document), capture.received_at)
        fields = {"received_at": expected.received.isoformat(), "event_key": key, "observation": asdict(expected.observation)}
        data = json.dumps(fields, ensure_ascii=False).encode()
        if len(data) > MAX_MANIFEST_BYTES:
            raise ValueError(f"Oversized event receipt: {key}")
        self.put_once(key, data, "application/json")
        event = self.receipt(key)
        if event != expected:
            raise ValueError(f"Conflicting event receipt: {key}")
        return event

    def collect(self, run_id: str, identity: str, fetch: Callable[[], Document]) -> SourceEvent:
        token = sha256(identity.encode()).hexdigest()
        prefix = run_prefix(run_id)
        key = f"{prefix}{token}.json"
        pending = f"pending/{prefix}{token}.zip"
        event = self.receipt(key)
        if event is None:
            capture = self.load(pending)
            if capture is None:
                candidate = Capture(fetch(), datetime.now(timezone.utc))
                self.put_once(pending, pack(candidate), "application/zip")
                capture = self.load(pending)
                if capture is None:
                    event = self.receipt(key)
                    if event is None:
                        raise RuntimeError(f"Missing staged event: {key}")
                    return event
            event = self.finish_capture(key, capture)
        self.acknowledge(pending)
        return event

    def prepare_legacy(self) -> None:
        for pending in self.pending():
            match = re.fullmatch(r"pending/([0-9a-f]{32})\.zip", pending)
            if match:
                capture = self.load(pending)
                if capture is not None:
                    self.finish_capture(f"legacy-pending/{match[1]}.json", capture)
                    self.acknowledge(pending)

    def events(self, prefix: str) -> Iterator[SourceEvent]:
        pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix)
        for page in pages:
            for entry in page.get("Contents", []):
                key = entry["Key"]
                event = self.receipt(key)
                if event is None:
                    raise RuntimeError(f"Missing event receipt: {key}")
                yield event


def run_prefix(run_id: str) -> str:
    return f"events/{sha256(run_id.encode()).hexdigest()}/"
