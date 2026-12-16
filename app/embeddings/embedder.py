"""Text embeddings: EmbeddingGemma run in-process with sentence-transformers.

The model is loaded once, on first use, in a worker thread (about 1.2 GB the first time, then from the
Hugging Face cache). If it cannot be loaded (no access to the gated model, no network, missing
packages) embeddings switch off with one warning and every check falls back to word matching.
"""
from __future__ import annotations

import threading
from typing import Literal, Optional, Protocol, Sequence

from app.utils.logger import get_logger

log = get_logger(__name__)

DIMENSIONS = 768  # vector(768) in the database
Kind = Literal["similarity", "query", "document"]


class Embedder(Protocol):
    model_name: str

    @property
    def available(self) -> bool: ...

    def encode(self, texts: Sequence[str], kind: Kind = "similarity") -> Optional[list[list[float]]]:
        """Unit-length vectors (cosine similarity = dot product), or None when embeddings are off."""


class SentenceTransformerEmbedder:
    # EmbeddingGemma's own task prompts (its model card); used when the model defines them
    _PROMPTS = {"similarity": "STS", "query": "query", "document": "document"}

    def __init__(self, model_name: str, token: Optional[str] = None):
        self.model_name = model_name
        self._token = token or None
        self._model = None
        self._failed = False
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return not self._failed

    def _load(self):
        if self._model is None and not self._failed:
            try:
                from sentence_transformers import SentenceTransformer

                model = SentenceTransformer(self.model_name, device="cpu", token=self._token)
                dims = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
                dim = dims()
                if dim != DIMENSIONS:
                    raise ValueError(f"model makes {dim}-number vectors; the database expects {DIMENSIONS}")
                self._model = model
                log.info("Embedding model %s loaded", self.model_name)
            except Exception as exc:
                self._failed = True
                log.warning("Embeddings are off (%s: %s); similarity checks use word matching only",
                            exc.__class__.__name__, str(exc).splitlines()[0][:200] if str(exc) else "")
        return self._model

    def encode(self, texts: Sequence[str], kind: Kind = "similarity") -> Optional[list[list[float]]]:
        if not texts:
            return []
        with self._lock:  # one model, one caller at a time
            model = self._load()
            if model is None:
                return None
            prompt = self._PROMPTS[kind]
            kwargs = {"prompt_name": prompt} if prompt in (getattr(model, "prompts", None) or {}) else {}
            vectors = model.encode(list(texts), normalize_embeddings=True, convert_to_numpy=True, **kwargs)
        return [v.astype(float).tolist() for v in vectors]


def build_embedder(model_name: str, enabled: bool, token: Optional[str] = None) -> Optional[Embedder]:
    return SentenceTransformerEmbedder(model_name, token) if enabled and model_name.strip() else None
