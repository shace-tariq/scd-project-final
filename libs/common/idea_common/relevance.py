"""When does a search hit count as relevant evidence? One rule for every agent.

Calibrated on the 32 labelled ideas with bge-small + the MiniLM cross-encoder (eval/calibration, ADR 0006):
cosine similarity alone is compressed (unrelated ideas still reach 0.66-0.70), while the reranker score puts
thin-evidence ideas near -10 and ideas with real evidence between -3 and +3. A hit is relevant when both
pass. Card-level similarity results (no reranker score) are judged on cosine only.
"""

from __future__ import annotations

import os
from typing import Any

DEFAULT_MIN_SIM = 0.6
DEFAULT_MIN_RERANK = -6.0


def min_rerank() -> float:
    return float(os.environ.get("EVIDENCE_MIN_RERANK", str(DEFAULT_MIN_RERANK)))


def is_relevant(hit: dict[str, Any], min_sim: float, min_rerank_score: float | None = None) -> bool:
    if float(hit.get("similarity", 0.0)) < min_sim:
        return False
    if "score" not in hit:
        return True
    floor = min_rerank() if min_rerank_score is None else min_rerank_score
    return float(hit["score"]) >= floor
