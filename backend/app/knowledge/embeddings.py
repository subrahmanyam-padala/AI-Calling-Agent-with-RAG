from collections.abc import Sequence
from functools import lru_cache
from math import fsum, sqrt
from pathlib import Path
from threading import Lock
from typing import Protocol

from fastembed import TextEmbedding

from backend.app.core.errors import ApiError

BGE_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIMENSIONS = 384


@lru_cache(maxsize=1)
def _load_model(cache: Path) -> TextEmbedding:
    return TextEmbedding(model_name=BGE_MODEL, cache_dir=str(cache), threads=2)


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    dot = fsum(a * b for a, b in zip(left, right, strict=True))
    denominator = sqrt(fsum(a * a for a in left) * fsum(b * b for b in right))
    return dot / denominator if denominator else 0.0


class Embeddings(Protocol):
    def query(self, text: str) -> list[float]: ...

    def passages(self, texts: Sequence[str]) -> list[list[float]]: ...


class BgeEmbeddings:
    _lock = Lock()

    def __init__(self, cache: Path) -> None:
        self._cache = cache
        self._model: TextEmbedding | None = None

    def _load(self) -> TextEmbedding:
        with self._lock:
            if self._model is None:
                self._model = _load_model(self._cache)
            return self._model

    def prepare(self) -> None:
        # Exercise the actual inference path before accepting requests on a populated index.
        self.query("knowledge index")

    def query(self, text: str) -> list[float]:
        try:
            return next(self._load().query_embed(text)).tolist()
        except Exception as exc:
            raise ApiError(503, "embedding_unavailable", "The embedding model could not process the query.") from exc

    def passages(self, texts: Sequence[str]) -> list[list[float]]:
        try:
            return [vector.tolist() for vector in self._load().passage_embed(texts, batch_size=32)]
        except Exception as exc:
            raise ApiError(503, "embedding_unavailable", "The embedding model could not process the passages.") from exc
