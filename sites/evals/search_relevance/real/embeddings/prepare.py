import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import tarfile

from pypdf import PdfReader
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


ROOT = Path(__file__).resolve().parent


def read_document(pdf_dir, digest, url, rows):
    path = pdf_dir / f"{digest}.pdf"
    if not path.exists():
        if not url.startswith("https://ad.easa.europa.eu/blob/"):
            raise ValueError(f"Unexpected source URL: {url}")
        with requests.Session() as session:
            retry = Retry(total=2, status_forcelist=(429, 500, 502, 503, 504), backoff_factor=1)
            session.mount("https://ad.easa.europa.eu/", HTTPAdapter(max_retries=retry))
            response = session.get(url, timeout=(15, 60), headers={"User-Agent": "Mozilla/5.0"})
            response.raise_for_status()
        if sha256(response.content).hexdigest() != digest:
            raise ValueError(f"PDF changed since the benchmark: {url}")
        path.write_bytes(response.content)
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"PDF cache does not match the manifest: {path}")
    pages = PdfReader(path).pages
    if len(pages) != len(rows):
        raise ValueError(f"Page count mismatch: {path}")
    texts = {}
    for row in rows:
        number = row["address"]["page"]
        text = pages[number - 1].extract_text()
        if sha256(text.encode()).hexdigest() != row["text_sha256"]:
            raise ValueError(f"Extracted text mismatch: {path}, page {number}")
        texts[row["id"]] = text
    return texts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    pdf_dir = args.work / "pdf"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(ROOT.parent / "results.tar.gz") as archive:
        manifest_bytes = archive.extractfile("manifest.json").read()
    manifest = json.loads(manifest_bytes)
    documents = {}
    for row in manifest["fragments"]:
        documents.setdefault((row["artifact_sha"], row["source_url"]), []).append(row)
    texts = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(read_document, pdf_dir, digest, url, rows)
                   for (digest, url), rows in documents.items()]
        for future in futures:
            texts.update(future.result())
    if len(texts) != manifest["count"]:
        raise ValueError("The reconstructed corpus does not match the manifest")
    sources = [dict(row, text=texts[row["id"]]) for row in manifest["fragments"]]
    (args.work / "manifest.json").write_bytes(manifest_bytes)
    (args.work / "corpus.json").write_text(json.dumps(sources, ensure_ascii=False))
    print(f"Verified {len(texts)} pages from {len(documents)} EASA PDFs")


if __name__ == "__main__":
    main()
