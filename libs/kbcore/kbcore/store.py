"""Knowledge-base persistence: ingestion pipeline (dedupe, chunk, embed, upsert) and corpus loading."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from idea_common.schemas import IdeaCard

from .text import Embedder, chunk_text, dedupe_key


@dataclass
class Chunk:
    chunk_id: str
    card_id: str
    text: str
    date: date | None


@dataclass
class Corpus:
    """Everything the in-memory index needs. Embeddings row i belongs to chunks[i]."""

    cards: dict[str, dict[str, Any]] = field(default_factory=dict)
    chunks: list[Chunk] = field(default_factory=list)
    embeddings: np.ndarray = field(default_factory=lambda: np.zeros((0, 384), dtype=np.float32))


@dataclass
class IngestReport:
    run_id: str
    source: str
    received: int
    added: int
    updated: int
    dropped: int
    chunks: int
    dropped_reasons: dict[str, int] = field(default_factory=dict)


def read_jsonl(path: str | Path) -> list[IdeaCard]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(IdeaCard.model_validate_json(line))
    return out


def prepare(cards: Iterable[IdeaCard]) -> tuple[list[IdeaCard], dict[str, int]]:
    """Drop empty cards and duplicates (same product from two posts). Keeps the highest-scored copy."""
    best: dict[str, IdeaCard] = {}
    dropped = {"empty": 0, "duplicate": 0}
    for c in cards:
        if len(c.text.strip()) < 20 or not c.name.strip():
            dropped["empty"] += 1
            continue
        k = dedupe_key(c.name, c.url)
        if k in best:
            dropped["duplicate"] += 1
            if c.score > best[k].score:
                best[k] = c
        else:
            best[k] = c
    return list(best.values()), dropped


def chunk_cards(cards: Iterable[IdeaCard]) -> list[Chunk]:
    out = []
    for c in cards:
        body = f"{c.name}: {c.summary}. {c.text}" if c.summary not in c.text else f"{c.name}: {c.text}"
        for i, piece in enumerate(chunk_text(body)):
            out.append(Chunk(chunk_id=f"{c.id}#c{i}", card_id=c.id, text=piece, date=c.published_at))
    return out


def _card_row(c: IdeaCard) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name[:255],
        "one_liner": c.summary,
        "problem": c.problem,
        "customer": c.customer,
        "niche_tags": c.niche_tags,
        "kind": c.kind,
        "score": c.score,
        "published_at": c.published_at,
        "text": c.text,
        "dedupe_key": dedupe_key(c.name, c.url),
    }


def ingest(engine: Engine, cards: Iterable[IdeaCard], embedder: Embedder, source: str = "batch") -> IngestReport:
    """Repeatable: re-running with the same cards updates rows in place and adds nothing."""
    from ideadb.models import card_sources, ingestion_runs
    from ideadb.models import cards as cards_t
    from ideadb.models import chunks as chunks_t

    received = list(cards)
    kept, dropped = prepare(received)
    run_id = "ing_" + uuid.uuid4().hex[:10]
    with engine.begin() as conn:
        existing_keys = {r[0]: r[1] for r in conn.execute(select(cards_t.c.dedupe_key, cards_t.c.id))}
        added = updated = 0
        final: list[IdeaCard] = []
        for c in kept:
            key = dedupe_key(c.name, c.url)
            if key in existing_keys and existing_keys[key] != c.id:
                c = c.model_copy(update={"id": existing_keys[key]})  # same product, other post: merge
            if key in existing_keys:
                updated += 1
            else:
                added += 1
            final.append(c)
            row = _card_row(c)
            stmt = insert(cards_t).values(**row)
            conn.execute(
                stmt.on_conflict_do_update(index_elements=["id"], set_={k: v for k, v in row.items() if k != "id"})
            )
            src = {"card_id": c.id, "platform": c.source, "url": c.url, "fetched_at": c.fetched_at}
            conn.execute(
                insert(card_sources)
                .values(**src)
                .on_conflict_do_update(
                    index_elements=["card_id", "platform"], set_={"url": c.url, "fetched_at": c.fetched_at}
                )
            )

        chs = chunk_cards(final)
        if chs:
            vecs = embedder.embed([ch.text for ch in chs])
            conn.execute(delete(chunks_t).where(chunks_t.c.card_id.in_([c.id for c in final])))
            conn.execute(
                insert(chunks_t),
                [
                    {
                        "chunk_id": ch.chunk_id,
                        "card_id": ch.card_id,
                        "text": ch.text,
                        "embedding": vecs[i].tolist(),
                        "date": ch.date,
                    }
                    for i, ch in enumerate(chs)
                ],
            )
        conn.execute(
            insert(ingestion_runs).values(
                run_id=run_id, source=source, added=added, updated=updated, dropped=sum(dropped.values()), ok=True
            )
        )
    return IngestReport(run_id, source, len(received), added, updated, sum(dropped.values()), len(chs), dropped)


def load_corpus(engine: Engine) -> Corpus:
    from ideadb.models import card_sources
    from ideadb.models import cards as cards_t
    from ideadb.models import chunks as chunks_t

    corpus = Corpus()
    with engine.connect() as conn:
        for r in conn.execute(select(cards_t)).mappings():
            corpus.cards[r["id"]] = {**dict(r), "sources": []}
        for r in conn.execute(select(card_sources)).mappings():
            if r["card_id"] in corpus.cards:
                corpus.cards[r["card_id"]]["sources"].append(
                    {"platform": r["platform"], "url": r["url"], "fetched_at": r["fetched_at"]}
                )
        rows = conn.execute(
            select(
                chunks_t.c.chunk_id, chunks_t.c.card_id, chunks_t.c.text, chunks_t.c.date, chunks_t.c.embedding
            ).order_by(chunks_t.c.chunk_id)
        ).all()
    corpus.chunks = [Chunk(r[0], r[1], r[2], r[3]) for r in rows]
    corpus.embeddings = (
        np.array([np.asarray(r[4], dtype=np.float32) for r in rows], dtype=np.float32) if rows else corpus.embeddings
    )
    return corpus


def corpus_from_cards(cards: Iterable[IdeaCard], embedder: Embedder) -> Corpus:
    """Build the corpus in memory from a JSONL snapshot (no database: tests, CI retrieval gate, demos)."""
    kept, _ = prepare(cards)
    corpus = Corpus()
    for c in kept:
        corpus.cards[c.id] = {
            **_card_row(c),
            "sources": [{"platform": c.source, "url": c.url, "fetched_at": c.fetched_at}],
        }
    corpus.chunks = chunk_cards(kept)
    if corpus.chunks:
        corpus.embeddings = embedder.embed([c.text for c in corpus.chunks])
    return corpus


def stats(engine: Engine) -> dict[str, Any]:
    from ideadb.models import cards as cards_t
    from ideadb.models import ingestion_runs

    with engine.connect() as conn:
        n = conn.execute(select(func.count()).select_from(cards_t)).scalar_one()
        last = (
            conn.execute(select(ingestion_runs).order_by(ingestion_runs.c.finished_at.desc()).limit(5)).mappings().all()
        )
    return {"cards": n, "recent_ingestions": [json.loads(json.dumps(dict(r), default=str)) for r in last]}
