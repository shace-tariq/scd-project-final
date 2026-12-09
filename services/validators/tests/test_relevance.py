"""The shared relevance rule (calibrated in ADR 0006)."""

from __future__ import annotations

from idea_common.relevance import is_relevant


def test_needs_both_cosine_and_reranker() -> None:
    assert is_relevant({"similarity": 0.7, "score": 1.2}, 0.6, -6.0)
    assert not is_relevant({"similarity": 0.7, "score": -9.9}, 0.6, -6.0)  # thin idea: reranker says no
    assert not is_relevant({"similarity": 0.55, "score": 3.0}, 0.6, -6.0)
    assert is_relevant({"similarity": 0.65}, 0.6, -6.0)  # card-level similarity has no reranker score


def test_reranker_floor_from_env(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("EVIDENCE_MIN_RERANK", "0")
    assert not is_relevant({"similarity": 0.7, "score": -1.0}, 0.6)
