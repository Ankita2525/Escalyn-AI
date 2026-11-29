"""Local embeddings. FastEmbed runs the model with ONNX Runtime on the CPU: no API, no cost."""

import hashlib
import math
import re
from functools import lru_cache
from typing import Any, Protocol

from app.config import KnowledgeSettings

EMBED_DIM = 384


class Embedder(Protocol):
    name: str
    min_similarity: float  # default evidence threshold: scores differ per model

    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedder:
    # UNCALIBRATED starting point. Calibrate with `python -m app.evals.retrieval`.
    min_similarity = 0.65

    def __init__(self, model: str, cache_dir: str | None) -> None:
        from fastembed import TextEmbedding

        self.name = model
        self._model: Any = TextEmbedding(model_name=model, cache_dir=cache_dir)
        if len(self.embed_query("dimension check")) != EMBED_DIM:
            raise RuntimeError(f"{model} does not produce {EMBED_DIM}-dimension vectors")

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.passage_embed(texts, batch_size=32)]

    def embed_query(self, text: str) -> list[float]:
        vector: list[float] = next(iter(self._model.query_embed(text))).tolist()
        return vector


class HashEmbedder:
    """DETERMINISTIC SIMULATION for tests: hashed bag of words. Texts are "similar" only if
    they share words. It has no semantic understanding and its scores say nothing about the
    real model."""

    name = "hash-deterministic-simulation"
    min_similarity = 0.35

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * EMBED_DIM
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            if len(word) > 3 and word.endswith("s"):
                word = word[:-1]
            digest = hashlib.sha256(word.encode()).digest()
            vector[int.from_bytes(digest[:4]) % EMBED_DIM] += 1.0
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:  # a zero vector has no cosine distance
            vector[0], norm = 1.0, 1.0
        return [v / norm for v in vector]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


@lru_cache(maxsize=2)
def _cached(provider: str, model: str, cache_dir: str | None) -> Embedder:
    return HashEmbedder() if provider == "hash" else FastEmbedder(model, cache_dir)


def get_embedder(settings: KnowledgeSettings) -> Embedder:
    settings.assert_embedder_allowed()
    return _cached(
        settings.embedding_provider, settings.embedding_model, settings.fastembed_cache_dir
    )
