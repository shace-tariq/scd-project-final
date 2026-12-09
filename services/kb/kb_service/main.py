"""M6 Knowledge Base: hybrid search with reranking, filters, card ids for citations, coverage and freshness.

Corpus source, in order: Postgres (DATABASE_URL) or a JSONL snapshot (KB_SNAPSHOT).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any

from fastapi import HTTPException
from prometheus_client import Gauge, Histogram
from pydantic import BaseModel, Field

from idea_common.schemas import IdeaCard
from idea_common.service import create_app
from kbcore.index import Hit, HybridIndex, SearchRequest
from kbcore.store import Corpus, corpus_from_cards, ingest, load_corpus, read_jsonl
from kbcore.text import get_embedder, get_reranker

log = logging.getLogger("kb")
SEARCH_LATENCY = Histogram("kb_search_seconds", "Search latency", ["mode"])
CARDS = Gauge("kb_cards", "Cards in the index")

_state: dict[str, Any] = {"index": None, "loaded_at": 0.0, "error": None}
_lock = threading.Lock()
_load_lock = threading.Lock()  # one corpus/model load at a time (probes and requests used to start several)
_cache: OrderedDict[str, list[Hit]] = OrderedDict()  # recent searches; cleared on reload
_cache_lock = threading.Lock()
CACHE_SIZE = int(os.environ.get("KB_SEARCH_CACHE", "256"))


def _load() -> HybridIndex:
    embedder = get_embedder()
    if os.environ.get("DATABASE_URL"):
        from ideadb import engine

        corpus = load_corpus(engine())
    elif os.environ.get("KB_SNAPSHOT"):
        corpus = corpus_from_cards(read_jsonl(os.environ["KB_SNAPSHOT"]), embedder)
    else:
        corpus = Corpus()
    idx = HybridIndex(corpus, embedder, get_reranker())
    CARDS.set(len(corpus.cards))
    return idx


def reload() -> dict[str, Any]:
    started = time.time()
    with _load_lock:
        idx = _load()
        with _lock:
            _state["index"] = idx
            _state["loaded_at"] = time.time()
            _state["error"] = None
        with _cache_lock:
            _cache.clear()
    return {
        "cards": len(idx.corpus.cards),
        "chunks": len(idx.corpus.chunks),
        "seconds": round(time.time() - started, 2),
    }


def index() -> HybridIndex:
    if _state["index"] is None:
        with _load_lock:  # the first caller loads; the others wait for it instead of loading again
            if _state["index"] is None:
                _load_in_place()
    return _state["index"]  # type: ignore[no-any-return]


def _load_in_place() -> None:
    try:
        idx = _load()
    except Exception as exc:
        _state["error"] = str(exc)
        raise
    with _lock:
        _state["index"] = idx
        _state["loaded_at"] = time.time()
        _state["error"] = None


def _background_load() -> None:
    try:
        index()
    except Exception as exc:
        log.error("kb index load failed: %s", exc)


def _ready() -> bool | str:
    """Never loads on the probe thread: a 3s probe used to start a 30s+ load, again on every probe."""
    if _state["index"] is not None:
        return True
    if not _load_lock.locked():
        threading.Thread(target=_background_load, daemon=True).start()
    return f"load failed: {_state['error']}" if _state["error"] else "index loading"


app = create_app("kb", _ready)


@app.on_event("startup")
def _warm() -> None:
    """Load the corpus and both ONNX models at start, not on the first user search."""
    threading.Thread(target=_background_load, daemon=True).start()


@app.post("/search", response_model=list[Hit])
def search(req: SearchRequest) -> list[Hit]:
    started = time.perf_counter()
    idx = index()
    key = json.dumps([_state["loaded_at"], req.model_dump(mode="json")], sort_keys=True)
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
    if cached is not None:
        SEARCH_LATENCY.labels("cache").observe(time.perf_counter() - started)
        return [h.model_copy() for h in cached]
    hits = idx.search(req)
    with _cache_lock:
        _cache[key] = hits
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    took = time.perf_counter() - started
    SEARCH_LATENCY.labels(req.mode).observe(took)
    log.info("search k=%d candidates reranked in %.2fs: %s", req.k, took, req.query[:60])
    return [h.model_copy() for h in hits]


class SimilarRequest(BaseModel):
    text: str = Field(min_length=2)
    k: int = Field(default=5, ge=1, le=50)
    kinds: list[str] | None = None


@app.post("/similar")
def similar(req: SimilarRequest) -> list[dict[str, Any]]:
    idx = index()
    out = []
    for cid, sim in idx.similar_cards(req.text, req.k, req.kinds):
        c = idx.corpus.cards[cid]
        out.append(
            {
                "card_id": cid,
                "name": c["name"],
                "one_liner": c["one_liner"],
                "similarity": round(sim, 4),
                "kind": c["kind"],
                "sources": c["sources"],
                "niche": c.get("niche"),
            }
        )
    return out


@app.get("/evidence/{evidence_id}", response_model=Hit)
def evidence(evidence_id: str) -> Hit:
    hit = index().get_evidence(evidence_id)
    if hit is None:
        raise HTTPException(404, f"unknown evidence id {evidence_id}")
    return hit


class EvidenceBatch(BaseModel):
    ids: list[str]


@app.post("/evidence/batch")
def evidence_batch(req: EvidenceBatch) -> dict[str, Hit | None]:
    idx = index()
    return {e: idx.get_evidence(e) for e in req.ids[:200]}


@app.get("/cards/{card_id}")
def card(card_id: str) -> dict[str, Any]:
    c = index().corpus.cards.get(card_id)
    if c is None:
        raise HTTPException(404, "unknown card")
    return c


@app.get("/coverage")
def coverage() -> dict[str, Any]:
    out = index().coverage()
    out["loaded_at"] = _state["loaded_at"]
    return out


class IngestRequest(BaseModel):
    cards: list[IdeaCard]
    source: str = "api"


@app.post("/ingest")
def ingest_cards(req: IngestRequest) -> dict[str, Any]:
    if not os.environ.get("DATABASE_URL"):
        raise HTTPException(503, "ingestion needs DATABASE_URL")
    from ideadb import engine

    report = ingest(engine(), req.cards, get_embedder(), req.source)
    reloaded = reload()
    return {"report": report.__dict__, "index": reloaded}


@app.post("/reload")
def reload_endpoint() -> dict[str, Any]:
    return reload()
