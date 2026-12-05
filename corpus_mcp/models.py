from itertools import batched
import os
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


FIELDS = ("heading_prefixed", "text_prefixed", "heading_raw", "text_raw")


class Model:
    def __init__(self, name):
        root = Path(os.getenv("CORPUS_MODELS_DIR", Path(__file__).resolve().parents[1] / ".venv/corpus-models")) / name
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(os.getenv("CORPUS_MODEL_THREADS", "2"))
        options.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(root / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=192 if name == "bge" else 512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        self.name = name

    def encode(self, inputs):
        encoded = self.tokenizer.encode_batch(inputs)
        attrs = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        arrays = {spec.name: np.array([getattr(row, attrs[spec.name]) for row in encoded], dtype=np.int64)
                  for spec in self.model.get_inputs()}
        output = self.model.run(None, arrays)[0]
        if self.name == "bge":
            return output.reshape(-1)
        mask = arrays["attention_mask"][:, :, None].astype(np.float32)
        pooled = (output * mask).sum(axis=1) / mask.sum(axis=1)
        return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def with_vectors(materials, fields):
    encoder = Model("e5")
    for group in batched(materials, 4):
        rows = [dict(row) for row in group]
        for field in fields:
            texts = []
            for row in rows:
                content = row["text"]
                if field.startswith("heading") and row["title"]:
                    content = row["title"] + "\n" + content
                texts.append("passage: " + content if field.endswith("prefixed") else content)
            for row, vector in zip(rows, encoder.encode(texts), strict=True):
                row[field] = vector.tolist()
        yield from rows
