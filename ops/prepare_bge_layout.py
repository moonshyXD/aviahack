"""Split the pinned ONNX into graph and external weights for memory-mapped inference."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import onnx

from corpus_mcp.fetch_models import ASSETS, digest


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model_directory", type=Path, help="directory containing the installed BGE-M3 model")
    root = cli.parse_args().model_directory
    source = root / "model_quantized.onnx"
    if digest(source) != ASSETS["bge-m3"][1]:
        raise ValueError("Unexpected BGE-M3 weights")
    with TemporaryDirectory(dir=root) as work:
        graph = Path(work) / "model.onnx"
        onnx.save_model(onnx.load(source), graph, save_as_external_data=True,
                        all_tensors_to_one_file=True, location="weights.bin", size_threshold=1024)
        destination = root / "external"
        destination.mkdir(exist_ok=True)
        for name in ("weights.bin", "model.onnx"):
            (Path(work) / name).chmod(0o644)
            (Path(work) / name).replace(destination / name)
