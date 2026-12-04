"""M6 Knowledge Base: hybrid search with reranking, filters, card ids for citations, coverage and freshness.

Corpus source, in order: Postgres (DATABASE_URL) or a JSONL snapshot (KB_SNAPSHOT).
"""

from __future__ import annotations

import logging
import os
import threading
import time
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
    idx = _load()
    with _lock:
        _state["index"] = idx
        _state["loaded_at"] = time.time()
    return {
        "cards": len(idx.corpus.cards),
        "chunks": len(idx.corpus.chunks),
        "seconds": round(time.time() - started, 2),
    }


def index() -> HybridIndex:
    if _state["index"] is None:
        reload()
    return _state["index"]  # type: ignore[no-any-return]


def _ready() -> bool | str:
    try:
        return True if index() is not None else "index not loaded"
    except Exception as exc:
        return f"load failed: {exc}"


app = create_app("kb", _ready)


@app.post("/search", response_model=list[Hit])
def search(req: SearchRequest) -> list[Hit]:
    started = time.perf_counter()
    hits = index().search(req)
    SEARCH_LATENCY.labels(req.mode).observe(time.perf_counter() - started)
    return hits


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
