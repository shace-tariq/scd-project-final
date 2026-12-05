"""CI retrieval gate: hybrid + rerank must not drop below the stored baseline for the same embedder."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from run_eval import BASELINE, run  # noqa: E402

TOLERANCE = 0.02


def test_retrieval_not_below_baseline() -> None:
    res = run()
    base = json.loads(BASELINE.read_text()).get(res["embedder"])
    if base is None:
        pytest.fail(f"no baseline for embedder {res['embedder']}: run run_eval.py --update-baseline")
    got = res["hybrid+rerank"]
    for metric in ("hit@5", "mrr@10"):
        assert got[metric] >= base[metric] - TOLERANCE, f"{metric} dropped: {got[metric]} < baseline {base[metric]}"
