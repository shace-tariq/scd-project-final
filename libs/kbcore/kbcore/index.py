"""Hybrid search: vector (cosine) + keyword (BM25) fused with reciprocal rank fusion, then reranked."""

from __future__ import annotations

import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
from pydantic import BaseModel, Field
from rank_bm25 import BM25Okapi

from .store import Corpus
from .text import Embedder, Reranker, tokens


class SearchFilters(BaseModel):
    sources: list[str] | None = None
    niches: list[str] | None = None
    kinds: list[str] | None = None
    date_from: date | None = None
    date_to: date | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    k: int = Field(default=8, ge=1, le=50)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    mode: str = Field(default="hybrid", pattern="^(hybrid|vector|keyword)$")
    rerank: bool = True
    max_per_card: int = Field(default=1, ge=1, le=5)


class Hit(BaseModel):
    evidence_id: str
    card_id: str
    name: str
    quote: str
    source: str
    platforms: list[str]
    url: str
    published_at: date | None
    niche: str | None
    kind: str
    score: float
    similarity: float = 0.0  # cosine similarity between query and chunk
    vector_rank: int | None = None
    keyword_rank: int | None = None


@dataclass
class HybridIndex:
    corpus: Corpus
    embedder: Embedder
    reranker: Reranker
    rrf_k: int = 60
    pool: int = 60
    bm25: BM25Okapi | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        docs = [tokens(c.text) or ["_"] for c in self.corpus.chunks]
        self.bm25 = BM25Okapi(docs) if docs else None

    # ------------------------------------------------------------ filtering

    def _allowed(self, f: SearchFilters) -> np.ndarray:
        n = len(self.corpus.chunks)
        mask = np.ones(n, dtype=bool)
        if not any([f.sources, f.niches, f.kinds, f.date_from, f.date_to]):
            return mask
        for i, ch in enumerate(self.corpus.chunks):
            card = self.corpus.cards.get(ch.card_id, {})
            platforms = {s["platform"] for s in card.get("sources", [])}
            if f.sources and not platforms & set(f.sources):
                mask[i] = False
            elif f.niches and card.get("niche") not in f.niches:
                mask[i] = False
            elif f.kinds and card.get("kind") not in f.kinds:
                mask[i] = False
            elif f.date_from and (ch.date is None or ch.date < f.date_from):
                mask[i] = False
            elif f.date_to and (ch.date is None or ch.date > f.date_to):
                mask[i] = False
        return mask

    # ------------------------------------------------------------ search

    def vector_scores(self, query: str) -> np.ndarray:
        if not len(self.corpus.chunks):
            return np.zeros(0)
        q = self.embedder.embed([query])[0]
        return self.corpus.embeddings @ q

    def search(self, req: SearchRequest) -> list[Hit]:
        n = len(self.corpus.chunks)
        if n == 0:
            return []
        mask = self._allowed(req.filters)
        if not mask.any():
            return []
        vrank: dict[int, int] = {}
        krank: dict[int, int] = {}
        sims = self.vector_scores(req.query)
        if req.mode in ("hybrid", "vector"):
            vs = np.where(mask, sims, -np.inf)
            for r, i in enumerate(np.argsort(-vs)[: self.pool]):
                if np.isfinite(vs[i]):
                    vrank[int(i)] = r
        if req.mode in ("hybrid", "keyword") and self.bm25 is not None:
            ks = np.where(mask, self.bm25.get_scores(tokens(req.query)), -np.inf)
            for r, i in enumerate(np.argsort(-ks)[: self.pool]):
                if np.isfinite(ks[i]) and ks[i] > 0:
                    krank[int(i)] = r
        fused: dict[int, float] = {}
        for i, r in vrank.items():
            fused[i] = fused.get(i, 0.0) + 1.0 / (self.rrf_k + r)
        for i, r in krank.items():
            fused[i] = fused.get(i, 0.0) + 1.0 / (self.rrf_k + r)
        candidates = sorted(fused, key=lambda i: -fused[i])[: max(req.k * 4, 30)]
        if req.rerank and candidates:
            rs = self.reranker.scores(req.query, [self.corpus.chunks[i].text for i in candidates])
            order = [c for _, c in sorted(zip(rs, candidates, strict=True), key=lambda t: -t[0])]
            final_scores = dict(zip(candidates, rs, strict=True))
        else:
            order = candidates
            final_scores = fused
        hits: list[Hit] = []
        per_card: Counter[str] = Counter()
        for i in order:
            ch = self.corpus.chunks[i]
            if per_card[ch.card_id] >= req.max_per_card:
                continue
            per_card[ch.card_id] += 1
            hit = self._hit(i, float(final_scores[i]), vrank.get(i), krank.get(i))
            hit.similarity = round(float(sims[i]), 4)
            hits.append(hit)
            if len(hits) >= req.k:
                break
        return hits

    def _hit(self, i: int, score: float, vr: int | None, kr: int | None) -> Hit:
        ch = self.corpus.chunks[i]
        card = self.corpus.cards.get(ch.card_id, {})
        sources = card.get("sources", [])
        first = sources[0] if sources else {"platform": "unknown", "url": ""}
        return Hit(
            evidence_id=ch.chunk_id,
            card_id=ch.card_id,
            name=card.get("name", ""),
            quote=ch.text[:400],
            source=first["platform"],
            platforms=sorted({s["platform"] for s in sources}),
            url=first["url"],
            published_at=card.get("published_at"),
            niche=card.get("niche"),
            kind=card.get("kind", "product"),
            score=round(score, 5),
            vector_rank=vr,
            keyword_rank=kr,
        )

    # ------------------------------------------------------------ helpers for agents

    def similar_cards(self, text: str, k: int = 5, kinds: list[str] | None = None) -> list[tuple[str, float]]:
        """Card-level cosine similarity (max over chunks); used for the duplicate gate and competition."""
        if not len(self.corpus.chunks):
            return []
        sims = self.vector_scores(text)
        best: dict[str, float] = {}
        for i, s in enumerate(sims):
            cid = self.corpus.chunks[i].card_id
            if kinds and self.corpus.cards.get(cid, {}).get("kind") not in kinds:
                continue
            if s > best.get(cid, -1.0):
                best[cid] = float(s)
        return sorted(best.items(), key=lambda t: -t[1])[:k]

    def get_evidence(self, evidence_id: str) -> Hit | None:
        for i, ch in enumerate(self.corpus.chunks):
            if ch.chunk_id == evidence_id:
                return self._hit(i, 1.0, None, None)
        return None

    def coverage(self) -> dict[str, Any]:
        """Freshness and coverage tracking (M6 must-have)."""
        by_source: Counter[str] = Counter()
        by_niche: Counter[str] = Counter()
        by_kind: Counter[str] = Counter()
        dates = []
        fetched = []
        for c in self.corpus.cards.values():
            for s in c.get("sources", []):
                by_source[s["platform"]] += 1
                if s.get("fetched_at"):
                    fetched.append(
                        s["fetched_at"]
                        if isinstance(s["fetched_at"], date)
                        else date.fromisoformat(str(s["fetched_at"]))
                    )
            by_niche[c.get("niche") or "unassigned"] += 1
            by_kind[c.get("kind", "product")] += 1
            if c.get("published_at"):
                d = c["published_at"]
                dates.append(d if isinstance(d, date) else date.fromisoformat(str(d)))
        today = datetime.now(UTC).date()
        recent = sum(1 for d in dates if (today - d).days <= 180)
        return {
            "cards": len(self.corpus.cards),
            "chunks": len(self.corpus.chunks),
            "by_source": dict(by_source),
            "by_kind": dict(by_kind),
            "by_niche": dict(by_niche.most_common()),
            "newest_published": str(max(dates)) if dates else None,
            "oldest_published": str(min(dates)) if dates else None,
            "share_published_last_180_days": round(recent / len(dates), 3) if dates else 0.0,
            "last_fetched": str(max(fetched)) if fetched else None,
            "embedder": self.embedder.name,
            "reranker": self.reranker.name,
        }
