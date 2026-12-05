from functools import lru_cache
from itertools import batched
from threading import Lock
import os
from pathlib import Path

import numpy as np

from . import production


FIELDS = ("heading_prefixed", "text_prefixed", "heading_raw", "text_raw")


class Model:
    def __init__(self, name):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        root = Path(os.getenv("CORPUS_MODELS_DIR", Path(__file__).resolve().parents[1] / ".venv/corpus-models")) / name
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(os.getenv("CORPUS_MODEL_THREADS", "2"))
        options.inter_op_num_threads = 1
        if name == production.MODEL:
            options.enable_cpu_mem_arena = False
        weights = root / "model_quantized.onnx"
        if name == production.MODEL and os.getenv("BGE_M3_MODEL_FILE"):
            weights = Path(os.environ["BGE_M3_MODEL_FILE"])
            options.add_session_config_entry("session.disable_prepacking", "1")
            options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        try:
            self.model = ort.InferenceSession(str(weights), options, providers=["CPUExecutionProvider"])
            self.tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        except Exception as error:
            raise RuntimeError(f"Cannot load the local {name} model") from error
        self.tokenizer.enable_truncation(max_length=192 if name == "bge" else 512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        self.name = name

    def encode(self, inputs):
        encoded = self.tokenizer.encode_batch(inputs)
        attrs = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        arrays = {spec.name: np.array([getattr(row, attrs[spec.name]) for row in encoded], dtype=np.int64)
                  for spec in self.model.get_inputs()}
        if self.name == production.MODEL:
            dense, = self.model.run(["dense_vecs"], arrays)
            if dense.shape != (len(inputs), production.DIMENSIONS):
                raise ValueError("Invalid BGE-M3 output shape")
            norms = np.linalg.norm(dense, axis=1, keepdims=True)
            if not np.isfinite(norms).all() or np.any(norms == 0):
                raise ValueError("Invalid BGE-M3 vector")
            return dense / norms
        output = self.model.run(None, arrays)[0]
        if self.name == "bge":
            return output.reshape(-1)
        mask = arrays["attention_mask"][:, :, None].astype(np.float32)
        pooled = (output * mask).sum(axis=1) / mask.sum(axis=1)
        return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


_dense_lock = Lock()


class RemoteDenseModel:
    def __init__(self, endpoint):
        self.endpoint = endpoint

    def encode(self, inputs):
        import requests

        response = requests.post(self.endpoint, json={"inputs": list(inputs)}, timeout=(4, 60))
        response.raise_for_status()
        vectors = np.asarray(response.json()["vectors"], dtype=np.float32)
        if vectors.shape != (len(inputs), production.DIMENSIONS) or not np.isfinite(vectors).all():
            raise ValueError("Invalid BGE-M3 response")
        return vectors


@lru_cache(maxsize=1)
def _load_dense_model():
    if endpoint := os.getenv("BGE_M3_ENDPOINT"):
        return RemoteDenseModel(endpoint)
    return Model(production.MODEL)


def dense_model():
    # HTTP searches and run preparation share the same weights in the API process.
    with _dense_lock:
        return _load_dense_model()


def with_vectors(materials, fields):
    models = {field: production.MODEL if field == production.VECTOR_FIELD else "e5" for field in fields}
    encoders = {name: Model(name) for name in set(models.values())}
    for group in batched(materials, 4):
        rows = [dict(row) for row in group]
        for field in fields:
            texts = []
            for row in rows:
                content = row["text"]
                if field == production.VECTOR_FIELD or (field.startswith("heading") and row["title"]):
                    content = (row["title"] or "") + "\n" + content
                texts.append("passage: " + content if field.endswith("prefixed") else content)
            for row, vector in zip(rows, encoders[models[field]].encode(texts), strict=True):
                row[field] = vector.tolist()
        yield from rows
