"""M7 tests: clustering into named niches, monthly series, trend status, gaps, profile matching."""

from __future__ import annotations

from datetime import date

from analyst_service.niches import classify, compute, extract_gaps, match_profile, trend_slope
from idea_common.schemas import IdeaCard
from kbcore.store import corpus_from_cards
from kbcore.text import HashEmbedder


def cards() -> list[IdeaCard]:
    out = []
    topics = [
        ("budget", "Track spending budgets money savings bank"),
        ("flashcards", "Flashcards spaced repetition study exams students"),
        ("kubernetes", "Kubernetes cluster monitoring pods deploy"),
    ]
    for t, (name, text) in enumerate(topics):
        for i in range(8):
            month = 1 + (i if t == 0 else 0)  # budget niche grows over the months
            out.append(
                IdeaCard(
                    id=f"card_{t}_{i}",
                    name=f"{name}{i}",
                    summary=text,
                    source=["hackernews", "github", "devto"][i % 3],
                    url=f"https://x.com/{t}/{i}",
                    published_at=date(2026, month, 3),
                    fetched_at=date(2026, 12, 1),
                    text=f"{text}. I wish it had export to csv for {name}.",
                )
            )
    return out


def test_compute_niches() -> None:
    corpus = corpus_from_cards(cards(), HashEmbedder())
    niches = compute(corpus, k=3, today=date(2026, 12, 8))
    assert len(niches) == 3
    assert sum(n.size for n in niches) == 24
    names = " ".join(n.name for n in niches)
    assert "budget" in names or "spending" in names
    assert all(len(n.monthly) == 12 for n in niches)
    assert all(n.gaps for n in niches)
    assert all(g["evidence_id"].endswith("#c0") for n in niches for g in n.gaps)


def test_trend_and_status() -> None:
    assert trend_slope([0, 1, 2, 3, 4, 5]) > 0.05
    assert trend_slope([5, 4, 3, 2, 1, 0]) < -0.05
    assert trend_slope([0, 0, 0]) == 0.0
    assert classify(0.2, 10, 50) == "rising"
    assert classify(0.0, 60, 50) == "saturated"
    assert classify(0.0, 10, 50) == "flat"
    assert classify(-0.2, 10, 50) == "declining"


def test_extract_gaps() -> None:
    gaps = extract_gaps(
        "Nice tool. I wish there was a way to share decks with classmates. Is there a tool that syncs with Notion?"
    )
    assert len(gaps) == 2


def test_match_profile_prefers_interest() -> None:
    corpus = corpus_from_cards(cards(), HashEmbedder())
    niches = compute(corpus, k=3, today=date(2026, 12, 8))
    ranked = match_profile(niches, interests=["flashcards"], skills=["python"], wish="study")
    assert "flashcards" in ranked[0]["keywords"] or "flashcards" in ranked[0]["name"]
