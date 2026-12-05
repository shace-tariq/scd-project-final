"""Retrieval quality on the hand-written queries (M6 must-have).

python eval/retrieval/run_eval.py                       # prints a table, writes eval/results/retrieval.json
python eval/retrieval/run_eval.py --update-baseline     # after an intended improvement
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import yaml

from kbcore.index import HybridIndex, SearchRequest
from kbcore.store import corpus_from_cards, read_jsonl
from kbcore.text import OverlapReranker, get_embedder, get_reranker

ROOT = Path(__file__).resolve().parents[2]
QUERIES = ROOT / "eval/retrieval/queries.yaml"
BASELINE = ROOT / "eval/retrieval/baseline.json"
SNAPSHOT = Path(os.environ.get("KB_SNAPSHOT", ROOT / "data/snapshot/cards.jsonl"))


def evaluate(idx: HybridIndex, queries: list[dict[str, Any]], mode: str, rerank: bool) -> dict[str, float]:
    hits5 = 0
    mrr = 0.0
    recall5 = 0.0
    for q in queries:
        rel = set(q["relevant"])
        res = idx.search(SearchRequest(query=q["query"], k=10, mode=mode, rerank=rerank))
        ids = [h.card_id for h in res]
        if rel & set(ids[:5]):
            hits5 += 1
        recall5 += len(rel & set(ids[:5])) / min(5, len(rel)) if rel else 0
        for rank, cid in enumerate(ids, 1):
            if cid in rel:
                mrr += 1 / rank
                break
    n = len(queries)
    return {"hit@5": round(hits5 / n, 3), "recall@5": round(recall5 / n, 3), "mrr@10": round(mrr / n, 3)}


def run() -> dict[str, Any]:
    queries = yaml.safe_load(QUERIES.read_text())["queries"]
    emb = get_embedder()
    corpus = corpus_from_cards(read_jsonl(SNAPSHOT), emb)
    reranker = get_reranker()
    idx = HybridIndex(corpus, emb, reranker)
    results = {
        "embedder": emb.name,
        "reranker": reranker.name,
        "queries": len(queries),
        "cards": len(corpus.cards),
        "keyword": evaluate(idx, queries, "keyword", False),
        "vector": evaluate(idx, queries, "vector", False),
        "hybrid": evaluate(idx, queries, "hybrid", False),
        "hybrid+rerank": evaluate(idx, queries, "hybrid", True),
    }
    if not isinstance(reranker, OverlapReranker):
        idx.reranker = OverlapReranker()
        results["hybrid+overlap-rerank"] = evaluate(idx, queries, "hybrid", True)
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()
    res = run()
    out = ROOT / "eval/results/retrieval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2))
    print(f"{'mode':24s} hit@5  recall@5  mrr@10   ({res['embedder']}, {res['cards']} cards, {res['queries']} queries)")
    for k, v in res.items():
        if isinstance(v, dict):
            print(f"{k:24s} {v['hit@5']:.3f}  {v['recall@5']:.3f}     {v['mrr@10']:.3f}")
    if args.update_baseline:
        base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
        base[res["embedder"]] = res["hybrid+rerank"]
        BASELINE.write_text(json.dumps(base, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
