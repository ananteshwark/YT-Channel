"""Text embeddings. Multilingual sentence-transformers on the GPU; a hashing fallback for tests."""
from __future__ import annotations

import hashlib
import math
import os
import re
from functools import lru_cache

import numpy as np

from pipeline import settings

_TOKEN = re.compile(r"\w+", re.UNICODE)


def _hashing_embed(texts: list[str], dim: int = 1024) -> np.ndarray:
    out = np.zeros((len(texts), dim), dtype=np.float32)
    for i, t in enumerate(texts):
        toks = _TOKEN.findall(t.lower())
        grams = toks + [f"{a} {b}" for a, b in zip(toks, toks[1:])]
        for g in grams:
            h = int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "little")
            out[i, h % dim] += 1.0 if (h >> 63) & 1 else -1.0
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return out / norms


@lru_cache(maxsize=1)
def _st_model():
    from sentence_transformers import SentenceTransformer

    cfg = settings.load()["embeddings"]
    return SentenceTransformer(cfg["model"])


def backend() -> str:
    return os.environ.get("EMBEDDINGS_BACKEND") or settings.load()["embeddings"]["backend"]


def embed(texts: list[str]) -> np.ndarray:
    """Return L2-normalised vectors, one row per text."""
    if backend() == "hashing":
        return _hashing_embed(texts)
    model = _st_model()
    # Long scripts exceed the model window; average chunk embeddings.
    rows = []
    for t in texts:
        chunks = _chunks(t, 200) or [""]
        vecs = model.encode(chunks, normalize_embeddings=True)
        v = np.mean(vecs, axis=0)
        rows.append(v / (np.linalg.norm(v) or 1.0))
    return np.vstack(rows).astype(np.float32)


def _chunks(text: str, words: int) -> list[str]:
    toks = text.split()
    return [" ".join(toks[i:i + words]) for i in range(0, len(toks), words)]


def cosine(a, b) -> float:
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = (np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
    v = float(np.dot(a, b) / denom)
    return 0.0 if math.isnan(v) else v
