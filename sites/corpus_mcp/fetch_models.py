"""Install pinned ONNX models into the local, untracked corpus model directory."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import tempfile
from urllib.request import urlopen


ASSETS = {
    "bge-m3": ("baby2008/bge-m3-onnx-int8/resolve/5687dd50f121f8d39ad7e66d8e772d47c2689a4d",
               "16de7ea1146ca427e14938ec3e9abfdcaff0e6ac76434cd693ac35d761250bcb",
               "249df0778f236f6ece390de0de746838ef25b9d6954b68c2ee71249e0a9d8fd4"),
    "e5": ("Xenova/multilingual-e5-small/resolve/761b726",
           "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
           "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
    "bge": ("onnx-community/bge-reranker-v2-m3-ONNX/resolve/6f5ff65298512715a1e669753bc754d2bc8f367b",
            "912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d",
            "8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3"),
}


def digest(path):
    checksum = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def install(root, name):
    revision, model_hash, tokenizer_hash = ASSETS[name]
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    weights = "model_quantized.onnx" if name == "bge-m3" else "onnx/model_quantized.onnx"
    for remote, expected in ((weights, model_hash), ("tokenizer.json", tokenizer_hash)):
        target = folder / Path(remote).name
        if target.is_file() and digest(target) == expected:
            continue
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
            temporary = Path(out.name)
            try:
                with urlopen(f"https://huggingface.co/{revision}/{remote}", timeout=60) as response:
                    for part in iter(lambda: response.read(1024 * 1024), b""):
                        out.write(part)
                out.flush()
                if digest(temporary) != expected:
                    raise ValueError(f"Unexpected SHA-256 for {name}/{target.name}")
                os.chmod(temporary, 0o644)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--models", nargs="+", choices=ASSETS, default=["bge-m3"])
    cli.add_argument("--directory", type=Path, default=Path(".venv/corpus-models"))
    args = cli.parse_args()
    for model in args.models:
        install(args.directory, model)
