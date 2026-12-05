"""Chunking, dedupe keys, embeddings and reranking shared by ingestion (M6i), the KB (M6) and the analyst (M7)."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import Protocol

import numpy as np

log = logging.getLogger("kbcore")

# One ONNX inference at a time per process. Each call already uses EMBED_THREADS threads; letting the
# 4 scorers' concurrent searches run their own inferences side by side puts 8+ threads on a 1.5 CPU limit,
# the pod is CPU-throttled and every search slows down together (the 30-60s KB timeouts).
INFER_LOCK = threading.Lock()
_MODEL_LOCK = threading.Lock()

EMBED_DIM = 384
_WORD = re.compile(r"[a-z0-9][a-z0-9+#.\-]*", re.IGNORECASE)
STOP = frozenset(
    "a an the and or of to in on for with is are was were be been it this that these those i we you they my our your "
    "as at by from about into over under than then so if but not no yes can will just do does did have has had show hn "
    "app tool new built build made make using use via get one all any more most out up how what why who which when "
    "there their them its also like need want s t".split()
)


def tokens(text: str) -> list[str]:
    return [w.lower().strip(".-") for w in _WORD.findall(text or "") if w.lower() not in STOP and len(w) > 1]


def normalize_url(url: str) -> str:
    u = re.sub(r"^https?://(www\.)?", "", (url or "").strip().lower())
    u = re.sub(r"[?#].*$", "", u)
    return u.rstrip("/")


def dedupe_key(name: str, url: str) -> str:
    """Same product reached through two posts collapses to one card: key on the normalised URL, else the name."""
    base = normalize_url(url)
    if base.startswith(("news.ycombinator.com", "dev.to")) or not base:
        base = "name:" + re.sub(r"[^a-z0-9]", "", (name or "").lower())
    return hashlib.sha1(base.encode()).hexdigest()


def chunk_text(text: str, max_chars: int = 600, overlap: int = 80) -> list[str]:
    """Sentence-aware chunks; each chunk keeps its card id through its position (card_id#cN)."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= max_chars:
        return [text] if text else []
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: list[str] = []
    cur = ""
    for s in sentences:
        if len(cur) + len(s) + 1 > max_chars and cur:
            chunks.append(cur.strip())
            cur = cur[-overlap:] + " " + s
        else:
            cur = f"{cur} {s}" if cur else s
        while len(cur) > max_chars * 1.5:  # one very long sentence
            chunks.append(cur[:max_chars])
            cur = cur[max_chars - overlap :]
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


# ---------------------------------------------------------------- embeddings


class Embedder(Protocol):
    name: str

    def embed(self, texts: Sequence[str]) -> np.ndarray: ...


class HashEmbedder:
    """Deterministic feature-hashing embedder: no download, used in tests and as an offline fallback."""

    name = "hash-384"

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), EMBED_DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            toks = tokens(t)
            grams = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]
            for g in grams:
                h = int.from_bytes(hashlib.md5(g.encode()).digest()[:4], "little")
                out[i, h % EMBED_DIM] += 1.0 if (h >> 31) & 1 else -1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


def _onnx_threads() -> int | None:
    """ONNX Runtime threads. By default it starts one per host core, which under a k8s CPU limit
    gets throttled hard and makes every query slow; EMBED_THREADS should match the pod's CPU limit."""
    v = os.environ.get("EMBED_THREADS", "").strip()
    return int(v) if v.isdigit() and int(v) > 0 else None


class FastEmbedder:
    """BAAI/bge-small-en-v1.5 via fastembed (ONNX, CPU). Model files are baked into the image."""

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5") -> None:
        from fastembed import TextEmbedding

        self.model = TextEmbedding(
            model_name=model, cache_dir=os.environ.get("FASTEMBED_CACHE"), threads=_onnx_threads()
        )
        self.name = model
        self._cache: OrderedDict[str, np.ndarray] = (
            OrderedDict()
        )  # query embeddings (the same idea is embedded by every scorer)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        hit = self._cache.get(texts[0]) if len(texts) == 1 else None
        if hit is not None:
            return hit[None, :].copy()
        with INFER_LOCK:
            vecs = np.array(list(self.model.embed(list(texts), batch_size=64)), dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        vecs = vecs / np.where(norms == 0, 1, norms)
        if len(texts) == 1:
            with _MODEL_LOCK:
                self._cache[texts[0]] = vecs[0]
                while len(self._cache) > 512:
                    self._cache.popitem(last=False)
        return vecs


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    with _MODEL_LOCK:
        return _get_embedder()


def _get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        kind = os.environ.get("EMBEDDER", "fastembed")
        if kind == "fastembed":
            try:
                _embedder = FastEmbedder()
            except Exception as exc:  # no model files and no internet: degrade, and say so
                log.warning("fastembed unavailable (%s); using hash embedder", exc)
                _embedder = HashEmbedder()
        else:
            _embedder = HashEmbedder()
    return _embedder


# ---------------------------------------------------------------- reranking


class Reranker(Protocol):
    name: str

    def scores(self, query: str, docs: Sequence[str]) -> list[float]: ...


class OverlapReranker:
    """Fallback reranker: weighted token overlap, favouring rare query words."""

    name = "overlap"

    def scores(self, query: str, docs: Sequence[str]) -> list[float]:
        q = set(tokens(query))
        if not q:
            return [0.0] * len(docs)
        out = []
        for d in docs:
            dt = set(tokens(d))
            out.append(sum(1.0 + 0.1 * len(w) for w in q & dt) / (len(q) + 1))
        return out


class CrossEncoderReranker:
    def __init__(self, model: str = "Xenova/ms-marco-MiniLM-L-6-v2") -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model = TextCrossEncoder(
            model_name=model, cache_dir=os.environ.get("FASTEMBED_CACHE"), threads=_onnx_threads()
        )
        self.name = model

    def scores(self, query: str, docs: Sequence[str]) -> list[float]:
        with INFER_LOCK:
            return [float(s) for s in self.model.rerank(query, list(docs))]


_reranker: Reranker | None = None


def get_reranker() -> Reranker:
    with _MODEL_LOCK:
        return _get_reranker()


def _get_reranker() -> Reranker:
    global _reranker
    if _reranker is None:
        if os.environ.get("RERANKER", "cross-encoder") == "cross-encoder":
            try:
                _reranker = CrossEncoderReranker()
            except Exception as exc:
                log.warning("cross-encoder unavailable (%s); using overlap reranker", exc)
                _reranker = OverlapReranker()
        else:
            _reranker = OverlapReranker()
    return _reranker
