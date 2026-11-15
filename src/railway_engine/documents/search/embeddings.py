"""Pinned local dense BGE-M3. No runtime model downloads or billed model calls."""

import hashlib
import json
import math
from pathlib import Path

MODEL = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
DIMENSION = 1024


def checked_vector(value):
    vector = [float(x) for x in value]
    if (
        len(vector) != DIMENSION
        or not all(math.isfinite(x) for x in vector)
        or not any(vector)
    ):
        raise ValueError("invalid dense embedding")
    return vector


class LocalEmbedder:
    model, revision, dimension = MODEL, REVISION, DIMENSION

    def __init__(self, root):
        self.root = Path(root).expanduser().resolve(strict=True)
        inventory = json.loads((self.root / "offline-assets.json").read_text())
        entry = inventory["models"]["bge-m3"]
        if entry["revision"] != REVISION:
            raise ValueError("embedding model revision mismatch")
        files = entry["files"]
        required = {
            "config.json",
            "pytorch_model.bin",
            "tokenizer.json",
            "modules.json",
            "sentence_bert_config.json",
            "1_Pooling/config.json",
        }
        if not {"bge-m3/" + name for name in required}.issubset(files):
            raise ValueError("incomplete local embedding inventory")
        for name, digest in files.items():
            path = (self.root / name).resolve(strict=True)
            if not path.is_relative_to(self.root) or not (
                name.startswith("bge-m3/") or name == "licenses/BGE-MIT.txt"
            ):
                raise ValueError("embedding inventory path escape")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError("embedding asset hash mismatch")
        self._encoder = None

    def encode(self, texts):
        if self._encoder is None:
            from sentence_transformers import SentenceTransformer

            self._encoder = SentenceTransformer(
                str(self.root / "bge-m3"),
                device="cpu",
                local_files_only=True,
                trust_remote_code=False,
                revision=REVISION,
            )
        texts = list(texts)
        limit = min(8192, self._encoder.max_seq_length)
        for text in texts:
            ids = self._encoder.tokenizer(
                text, truncation=False, add_special_tokens=True
            )["input_ids"]
            if len(ids) > limit:
                raise ValueError(
                    "embedding token limit exceeded; text retained for keyword search"
                )
        values = self._encoder.encode(
            texts,
            batch_size=4,
            show_progress_bar=False,
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        return [checked_vector(v) for v in values]
