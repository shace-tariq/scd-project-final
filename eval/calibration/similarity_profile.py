"""Print how many relevant sources each labelled idea gets at several similarity thresholds (real embeddings).

Used once to pick EVIDENCE_MIN_SIM / COMPETITOR_MIN_SIM / DUPLICATE_MIN_SIM for bge-small (ADR 0006).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("libs/common", "libs/kbcore", "libs/db")]

from kbcore.index import HybridIndex, SearchFilters, SearchRequest  # noqa: E402
from kbcore.store import corpus_from_cards, read_jsonl  # noqa: E402
from kbcore.text import get_embedder, get_reranker  # noqa: E402

TH = [0.5, 0.55, 0.6, 0.65, 0.7, 0.75]
RT = [-4.0, -2.0, 0.0, 2.0, 4.0]
emb = get_embedder()
idx = HybridIndex(corpus_from_cards(read_jsonl(str(ROOT / "data/snapshot/cards.jsonl")), emb), emb, get_reranker())
spec = yaml.safe_load((ROOT / "eval/verdicts/labelled.yaml").read_text())
print("embedder", os.environ.get("EMBEDDER"), "cards", len(idx.corpus.cards))
print(f"cosine thresholds {TH}; rerank thresholds {RT}; cells are cards(platforms)")
for it in spec["ideas"]:
    q = it["idea"]
    hits = idx.search(SearchRequest(query=q[:900], k=12))
    hits += idx.search(
        SearchRequest(
            query=q[:900] + " problem frustrating I wish missing",
            k=8,
            filters=SearchFilters(kinds=["complaint", "article"]),
        )
    )
    sims = sorted({h.card_id: h.similarity for h in hits}.items(), key=lambda x: -x[1])
    rr = sorted({h.card_id: h.score for h in hits}.items(), key=lambda x: -x[1])
    rcols = []
    for t in RT:
        ids = [c for c, s in rr if s >= t]
        plats = {src["platform"] for c in ids for src in idx.corpus.cards[c].get("sources", [])}
        rcols.append(f"{len(ids)}({len(plats)})")
    cols = []
    for t in TH:
        ids = [c for c, s in sims if s >= t]
        plats = {
            src["platform"] if isinstance(src, dict) else src
            for c in ids
            for src in idx.corpus.cards[c].get("sources", [])
        }
        cols.append(f"{len(ids)}({len(plats)})")
    top = idx.similar_cards(q, 1, ["product", "repo"])
    tops = f"{top[0][1]:.3f} {idx.corpus.cards[top[0][0]]['name'][:40]}" if top else "-"
    print(
        f"{it['id']:4s} {it['category']:12s} cos {' '.join(f'{s:.2f}' for _, s in sims[:3])} | {' '.join(cols)}"
        f" || rerank {' '.join(f'{s:.1f}' for _, s in rr[:4])} | {' '.join(rcols)} | {tops}"
    )
print(json.dumps({"done": True}))
