"""M7 Niche and Trend Analyst: clusters cards into named niches, builds monthly series, finds gaps."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer

from kbcore.store import Corpus
from kbcore.text import STOP

GAP_PATTERNS = [
    r"\bi wish\b[^.]{5,160}",
    r"\bis there (an?|any) (tool|app|way|service)\b[^.?]{3,160}",
    r"\b(frustrat\w+|annoy\w+|pain(ful)?)\b[^.]{5,160}",
    r"\b(too expensive|overpriced|pricing is)\b[^.]{0,160}",
    r"\b(missing|lacks?|doesn'?t support|no way to|can'?t)\b[^.]{5,160}",
    r"\balternative to\b[^.]{3,120}",
    r"\b(looking for|need) (an?|a better) \w+[^.]{0,140}",
]
GAP_RE = [re.compile(p, re.IGNORECASE) for p in GAP_PATTERNS]
# Platform tags and filler words that say nothing about a niche.
NAME_STOP = {
    "github",
    "open",
    "source",
    "free",
    "showdev",
    "webdev",
    "dev",
    "community",
    "submission",
    "buildinpublic",
    "sideprojects",
    "startup",
    "programming",
    "beginners",
    "tutorial",
    "discuss",
    "javascript",
    "here",
    "read",
    "building",
    "project",
    "projects",
    "mode",
    "demo",
    "day",
    "week",
    "first",
    "today",
    "now",
    "launch",
}


@dataclass
class Niche:
    id: str
    name: str
    size: int
    keywords: list[str]
    trend_slope: float
    status: str
    monthly: dict[str, dict[str, int]]
    card_ids: list[str] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    platforms: dict[str, int] = field(default_factory=dict)
    complaint_share: float = 0.0

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "size": self.size,
            "keywords": self.keywords,
            "trend_slope": self.trend_slope,
            "status": self.status,
            "platforms": self.platforms,
            "complaint_share": self.complaint_share,
            "gaps": len(self.gaps),
        }


def _months(n: int, today: date) -> list[str]:
    out = []
    y, m = today.year, today.month
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def card_vectors(corpus: Corpus) -> tuple[list[str], np.ndarray]:
    sums: dict[str, np.ndarray] = {}
    counts: Counter[str] = Counter()
    for i, ch in enumerate(corpus.chunks):
        v = corpus.embeddings[i]
        sums[ch.card_id] = sums.get(ch.card_id, 0) + v  # type: ignore[assignment,operator]
        counts[ch.card_id] += 1
    ids = sorted(sums)
    if not ids:
        return [], np.zeros((0, corpus.embeddings.shape[1] if corpus.embeddings.size else 384))
    mat = np.array([sums[c] / counts[c] for c in ids], dtype=np.float32)
    mat /= np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-9)
    return ids, mat


def extract_gaps(text: str) -> list[str]:
    found = []
    for rx in GAP_RE:
        for m in rx.finditer(text or ""):
            frag = m.group(0).strip()
            if len(frag) >= 15:
                found.append(frag[:200])
    return found


def trend_slope(series: list[int]) -> float:
    """Least-squares slope over the window, divided by the mean (relative growth per month)."""
    y = np.array(series, dtype=float)
    if y.sum() == 0:
        return 0.0
    x = np.arange(len(y))
    slope = float(np.polyfit(x, y, 1)[0])
    return round(slope / max(y.mean(), 1e-9), 4)


def classify(slope: float, size: int, size_p75: float) -> str:
    if slope >= 0.05:
        return "rising"
    if slope <= -0.05:
        return "declining"
    if size >= size_p75:
        return "saturated"
    return "flat"


def compute(
    corpus: Corpus, k: int | None = None, months: int = 12, today: date | None = None, seed: int = 7
) -> list[Niche]:
    today = today or datetime.now(UTC).date()
    ids, mat = card_vectors(corpus)
    if len(ids) < 4:
        return []
    k = k or int(min(30, max(4, round(np.sqrt(len(ids) / 3)))))
    k = min(k, len(ids))
    labels = KMeans(n_clusters=k, n_init=4, random_state=seed).fit_predict(mat)

    groups: dict[int, list[str]] = defaultdict(list)
    for cid, lab in zip(ids, labels, strict=True):
        groups[int(lab)].append(cid)

    # Name each cluster with its most distinctive words (class-based TF-IDF).
    docs = [
        " ".join(
            f"{corpus.cards[c]['name']} {corpus.cards[c]['one_liner']} {' '.join(corpus.cards[c].get('niche_tags') or [])}"
            for c in groups[g]
        )
        for g in sorted(groups)
    ]
    vec = TfidfVectorizer(
        stop_words=sorted(STOP | NAME_STOP),
        max_features=6000,
        ngram_range=(1, 2),
        min_df=1,
        token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z0-9+\-]{2,}\b",
    )
    tf = vec.fit_transform(docs)
    vocab = np.array(vec.get_feature_names_out())

    window = _months(months, today)
    sizes = [len(groups[g]) for g in sorted(groups)]
    p75 = float(np.percentile(sizes, 75))
    pending: list[Niche] = []
    for row, g in enumerate(sorted(groups)):
        weights = tf[row].toarray()[0]
        top = [w for w in vocab[np.argsort(-weights)][:12] if weights[list(vocab).index(w)] > 0]
        keywords: list[str] = []
        for w in top:
            if not any(w in kw or kw in w for kw in keywords):
                keywords.append(w)
            if len(keywords) == 5:
                break
        monthly: dict[str, dict[str, int]] = {m: {"launches": 0, "mentions": 0} for m in window}
        platforms: Counter[str] = Counter()
        gaps: list[dict[str, Any]] = []
        complaints = 0
        for cid in groups[g]:
            card = corpus.cards[cid]
            for s in card.get("sources", []):
                platforms[s["platform"]] += 1
            pub = card.get("published_at")
            key = str(pub)[:7] if pub else None
            if key in monthly:
                if card.get("kind") in ("product", "repo"):
                    monthly[key]["launches"] += 1
                else:
                    monthly[key]["mentions"] += 1
            if card.get("kind") == "complaint":
                complaints += 1
            for frag in extract_gaps(card.get("text", "")):
                gaps.append(
                    {
                        "text": frag,
                        "evidence_id": f"{cid}#c0",
                        "card_id": cid,
                        "card": card["name"],
                        "url": card["sources"][0]["url"] if card.get("sources") else "",
                    }
                )
        series = [monthly[m]["launches"] + monthly[m]["mentions"] for m in window]
        slope = trend_slope(series)
        nid = f"niche_{g:02d}"
        pending.append(
            Niche(
                id=nid,
                name=" / ".join(keywords[:3]) or nid,
                size=len(groups[g]),
                keywords=keywords,
                trend_slope=slope,
                status="flat",
                monthly=monthly,
                card_ids=groups[g],
                gaps=gaps[:50],
                platforms=dict(platforms),
                complaint_share=round(complaints / len(groups[g]), 3),
            )
        )
    # Status is relative to the median niche: the scouts fetch newest posts first, which inflates every slope.
    median = float(np.median([n.trend_slope for n in pending]))
    for n in pending:
        n.status = classify(n.trend_slope - median, n.size, p75)
    return sorted(pending, key=lambda n: -n.size)


def match_profile(niches: list[Niche], interests: list[str], skills: list[str], wish: str = "") -> list[dict[str, Any]]:
    """Rank niches for a student: overlap with interests/skills/wish, preferring rising niches with gaps."""
    terms = {t.lower() for t in interests + skills + re.findall(r"[a-zA-Z]{3,}", wish)}
    bonus = {"rising": 1.0, "flat": 0.4, "saturated": -0.3, "declining": -0.6}
    out = []
    for n in niches:
        words = set(" ".join(n.keywords).lower().split()) | {w.lower() for w in n.name.split()}
        overlap = len(terms & words)
        score = overlap * 2 + bonus[n.status] + min(len(n.gaps), 10) * 0.1
        out.append({**n.summary(), "fit": round(score, 3), "overlap": sorted(terms & words)})
    return sorted(out, key=lambda x: -x["fit"])
