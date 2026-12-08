"""M7 HTTP service: GET /niches, /niches/{id}, /gaps, /trends; POST /recompute, /match."""

from __future__ import annotations

import os
import threading
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from idea_common.service import create_app
from kbcore.store import Corpus, corpus_from_cards, load_corpus, read_jsonl
from kbcore.text import get_embedder

from .niches import Niche, compute, match_profile

_state: dict[str, Any] = {"niches": None}
_lock = threading.Lock()


def _corpus() -> Corpus:
    if os.environ.get("DATABASE_URL"):
        from ideadb import engine

        return load_corpus(engine())
    if os.environ.get("KB_SNAPSHOT"):
        return corpus_from_cards(read_jsonl(os.environ["KB_SNAPSHOT"]), get_embedder())
    return Corpus()


def _persist(niches: list[Niche]) -> None:
    if not os.environ.get("DATABASE_URL"):
        return
    from sqlalchemy import delete, insert, update

    from ideadb import engine
    from ideadb.models import cards, niche_stats
    from ideadb.models import niches as niches_t

    with engine().begin() as conn:
        conn.execute(delete(niche_stats))
        conn.execute(update(cards).values(niche=None))
        conn.execute(delete(niches_t))
        for n in niches:
            conn.execute(
                insert(niches_t).values(
                    id=n.id,
                    name=n.name,
                    size=n.size,
                    trend_slope=n.trend_slope,
                    status=n.status,
                    keywords=n.keywords,
                    gaps=n.gaps,
                )
            )
            conn.execute(insert(niche_stats), [{"niche_id": n.id, "month": m, **v} for m, v in n.monthly.items()])
            conn.execute(update(cards).where(cards.c.id.in_(n.card_ids)).values(niche=n.id))


def recompute() -> list[Niche]:
    niches = compute(_corpus(), k=int(os.environ["NICHE_K"]) if os.environ.get("NICHE_K") else None)
    _persist(niches)
    with _lock:
        _state["niches"] = niches
    return niches


def niches() -> list[Niche]:
    if _state["niches"] is None:
        recompute()
    return _state["niches"]  # type: ignore[no-any-return]


app = create_app("analyst")


@app.post("/recompute")
def recompute_endpoint() -> dict[str, Any]:
    ns = recompute()
    return {"niches": len(ns), "cards": sum(n.size for n in ns), "gaps": sum(len(n.gaps) for n in ns)}


@app.get("/niches")
def list_niches(status: str | None = None) -> list[dict[str, Any]]:
    return [n.summary() for n in niches() if status is None or n.status == status]


@app.get("/niches/{niche_id}")
def get_niche(niche_id: str) -> dict[str, Any]:
    for n in niches():
        if n.id == niche_id:
            return {**n.summary(), "monthly": n.monthly, "gaps": n.gaps, "card_ids": n.card_ids[:200]}
    raise HTTPException(404, "unknown niche")


@app.get("/gaps")
def gaps(niche: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    out = []
    for n in niches():
        if niche and n.id != niche:
            continue
        out.extend({**g, "niche": n.id, "niche_name": n.name} for g in n.gaps)
    return out[:limit]


@app.get("/trends")
def trends() -> dict[str, Any]:
    return {n.id: {"name": n.name, "status": n.status, "slope": n.trend_slope, "monthly": n.monthly} for n in niches()}


class MatchRequest(BaseModel):
    interests: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    wish: str = ""
    limit: int = 5


@app.post("/match")
def match(req: MatchRequest) -> list[dict[str, Any]]:
    return match_profile(niches(), req.interests, req.skills, req.wish)[: req.limit]


@app.get("/niche-of/{card_id}")
def niche_of(card_id: str) -> dict[str, Any]:
    for n in niches():
        if card_id in n.card_ids:
            return n.summary()
    raise HTTPException(404, "card not in any niche")
