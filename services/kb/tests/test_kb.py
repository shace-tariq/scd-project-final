"""M6 tests: hybrid search, filters, citations, coverage, dedupe and chunk ids."""

from __future__ import annotations

from datetime import date

from idea_common.schemas import IdeaCard
from kbcore.index import HybridIndex, SearchFilters, SearchRequest
from kbcore.store import chunk_cards, corpus_from_cards, prepare
from kbcore.text import HashEmbedder, OverlapReranker, chunk_text, dedupe_key


def card(
    i: int, name: str, text: str, source: str = "hackernews", d: str = "2026-01-01", url: str | None = None
) -> IdeaCard:
    return IdeaCard(
        id=f"card_{i}",
        name=name,
        summary=text[:60],
        source=source,
        url=url or f"https://x.com/{i}",
        published_at=date.fromisoformat(d),
        fetched_at=date(2026, 12, 1),
        text=text,
    )


CARDS = [
    card(1, "Budgetly", "Track personal spending and monthly budgets with bank sync"),
    card(
        2, "FlashFox", "Flashcards with spaced repetition for students preparing exams", source="github", d="2025-03-01"
    ),
    card(3, "InvoiceNinja", "Generate invoices for freelancers and send payment reminders", source="devto"),
    card(4, "Budgetly copy", "Track personal spending and monthly budgets with bank sync", url="https://www.x.com/1/"),
]


def index() -> HybridIndex:
    return HybridIndex(corpus_from_cards(CARDS, HashEmbedder()), HashEmbedder(), OverlapReranker())


def test_dedupe_by_url() -> None:
    kept, dropped = prepare(CARDS)
    assert len(kept) == 3 and dropped["duplicate"] == 1


def test_dedupe_key_ignores_scheme_and_slash() -> None:
    assert dedupe_key("a", "https://www.x.com/1/") == dedupe_key("b", "http://x.com/1")


def test_chunk_ids_keep_card_id() -> None:
    long = card(9, "Long", "Sentence number one is here. " * 80)
    ids = [c.chunk_id for c in chunk_cards([long])]
    assert len(ids) > 1 and all(i.startswith("card_9#c") for i in ids)


def test_chunk_text_bounds() -> None:
    parts = chunk_text("word " * 1000, max_chars=300)
    assert all(len(p) <= 450 for p in parts)


def test_hybrid_search_finds_relevant_card() -> None:
    hits = index().search(SearchRequest(query="spaced repetition flashcards", k=2))
    assert hits[0].card_id == "card_2"
    assert hits[0].evidence_id.startswith("card_2#c")
    assert hits[0].url.startswith("https://")


def test_filter_by_source_and_date() -> None:
    idx = index()
    hits = idx.search(SearchRequest(query="budgets invoices flashcards", k=5, filters=SearchFilters(sources=["devto"])))
    assert {h.card_id for h in hits} == {"card_3"}
    hits = idx.search(
        SearchRequest(query="budgets invoices flashcards", k=5, filters=SearchFilters(date_to=date(2025, 12, 31)))
    )
    assert {h.card_id for h in hits} == {"card_2"}


def test_keyword_and_vector_modes() -> None:
    idx = index()
    assert idx.search(SearchRequest(query="invoices freelancers", k=1, mode="keyword"))[0].card_id == "card_3"
    assert idx.search(SearchRequest(query="invoices freelancers", k=1, mode="vector"))[0].card_id == "card_3"


def test_get_evidence_and_coverage() -> None:
    idx = index()
    assert idx.get_evidence("card_1#c0") is not None
    assert idx.get_evidence("card_404#c0") is None
    cov = idx.coverage()
    assert cov["cards"] == 3 and set(cov["by_source"]) == {"hackernews", "github", "devto"}


def test_similar_cards() -> None:
    sims = index().similar_cards("track spending budgets bank", k=1)
    assert sims[0][0] == "card_1"


def test_empty_index() -> None:
    idx = HybridIndex(corpus_from_cards([], HashEmbedder()), HashEmbedder(), OverlapReranker())
    assert idx.search(SearchRequest(query="anything")) == []
