"""Read one address from the exact S3 artifact recorded in an open snapshot."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import os
import re
from xml.etree import ElementTree
from zipfile import ZipFile


def read_original(row, locator=None):
    from botocore.config import Config
    from botocore.session import get_session

    digest, key = row["artifact_sha"], row["s3_key"]
    if (row["s3_bucket"] != os.getenv("SITES_BUCKET", "aviation-corpus")
            or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not re.fullmatch(r"originals/sha256/" + digest + r"\.(pdf|txt|docx)", key)):
        raise ValueError("Invalid source in snapshot")
    client = get_session().create_client("s3", region_name="us-east-1",
        endpoint_url=os.getenv("SITES_S3_URL", "http://127.0.0.1:19000"),
        config=Config(connect_timeout=4, read_timeout=12, retries={"max_attempts": 2}))
    limit = 48 * 1024**2
    with closing(client):
        obj = client.get_object(Bucket=row["s3_bucket"], Key=key)
        with obj["Body"] as stream:
            if obj["ContentLength"] > limit:
                raise ValueError("Original exceeds the document size limit")
            raw = stream.read(limit + 1)
    if len(raw) > limit or sha256(raw).hexdigest() != digest:
        raise ValueError("Original differs from published SHA-256")
    address = locator or row["locator_key"]
    if address.startswith("word/document.xml:p:"):
        address = "paragraph:" + address.rsplit(":", 1)[1]
    position = re.fullmatch(r"(page|line|paragraph):([1-9][0-9]{0,7})", address)
    if not position:
        raise ValueError("Use page:N, line:N or paragraph:N")
    kind, number = position[1], int(position[2]) - 1
    if key.endswith(".pdf") and kind == "page":
        from pypdf import PdfReader
        text = PdfReader(BytesIO(raw)).pages[number].extract_text() or ""
    elif key.endswith(".txt") and kind == "line":
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = raw.decode("cp1251")
        text = content.splitlines()[number]
    elif key.endswith(".docx") and kind == "paragraph":
        with ZipFile(BytesIO(raw)) as archive:
            part = archive.getinfo("word/document.xml")
            if part.file_size > limit:
                raise ValueError("DOCX text exceeds the document size limit")
            tree = ElementTree.fromstring(archive.read(part))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        para = tree.findall(".//w:body//w:p", ns)[number]
        tags = {f"{{{ns['w']}}}{tag}": value for tag, value in (("t", None), ("br", "\n"), ("cr", "\n"), ("tab", "\t"))}
        text = "".join((node.text or "") if tags[node.tag] is None else tags[node.tag]
                       for node in para.iter() if node.tag in tags)
    else:
        raise ValueError("Locator does not match the source format")
    return dict(source_file=row["source_filename"], edition=row["edition_key"], sha256=digest,
                locator=address, text=text, s3_key=key)
