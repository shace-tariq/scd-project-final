"""M4 tests: cards are built from API data, a failing or empty source does not stop the others."""

from __future__ import annotations

from typing import Any

from scouts import run as runmod
from scouts.sources import devto, github, hackernews, keyword_queries, search_query

HN = {
    "hits": [
        {
            "title": "Show HN: Taskly – a planner for students",
            "url": "https://taskly.app",
            "objectID": "1",
            "created_at_i": 1735689600,
            "points": 40,
            "story_text": "We built it.",
        }
    ]
}
GH = {
    "items": [
        {
            "name": "notely",
            "full_name": "a/notely",
            "html_url": "https://github.com/a/notely",
            "description": "Offline notes",
            "topics": ["notes"],
            "created_at": "2025-02-01T00:00:00Z",
            "stargazers_count": 99,
        }
    ]
}
DEV = [
    {
        "title": "I built a budget app",
        "description": "Side project",
        "url": "https://dev.to/x/budget",
        "tag_list": ["showdev"],
        "published_at": "2025-03-01T00:00:00Z",
        "positive_reactions_count": 12,
    }
]


def fake_fetch(url: str, source: str) -> Any:
    if "algolia" in url:
        return HN if "search_by_date" in url and "created_at_i<" not in url else {"hits": []}
    if "github" in url:
        return GH
    if "dev.to" in url:
        return DEV if "page=1" in url else []
    raise AssertionError(url)


def test_hackernews_cards() -> None:
    cards = list(hackernews(fake_fetch, limit=5))
    assert cards[0].name == "Taskly"
    assert cards[0].summary == "a planner for students"
    assert cards[0].source == "hackernews" and cards[0].kind == "product"


def test_github_cards() -> None:
    cards = list(github(fake_fetch, limit=3))
    assert cards[0].url == "https://github.com/a/notely"
    assert cards[0].niche_tags == ["notes"]


def test_devto_cards() -> None:
    cards = list(devto(fake_fetch, limit=3))
    assert cards[0].source == "devto"


def test_ids_are_stable() -> None:
    a = list(hackernews(fake_fetch, limit=1))[0].id
    b = list(hackernews(fake_fetch, limit=1))[0].id
    assert a == b


def test_failing_source_does_not_stop_others(monkeypatch: Any, tmp_path: Any) -> None:
    def boom(fetch: Any, limit: int) -> Any:
        raise RuntimeError("source down")
        yield  # pragma: no cover

    monkeypatch.setitem(runmod.SOURCES, "hackernews", boom)
    monkeypatch.setattr(runmod, "ToolLayerFetch", lambda url: fake_fetch)
    report = runmod.run(["hackernews", "github"], 5, tmp_path / "c.jsonl", None, "http://tools")
    assert report["sources"]["hackernews"]["status"].startswith("failed")
    assert report["sources"]["github"]["cards"] == 1
    assert (tmp_path / "c.jsonl").read_text().count("\n") == 1


def test_empty_source_reports_zero(monkeypatch: Any, tmp_path: Any) -> None:
    monkeypatch.setattr(runmod, "ToolLayerFetch", lambda url: lambda u, s: [] if "dev.to" in u else {})
    report = runmod.run(["devto"], 5, None, None, "http://tools")
    assert report["sources"]["devto"] == {"cards": 0, "status": "ok", "seconds": report["sources"]["devto"]["seconds"]}


def test_keyword_queries_drop_labels_and_filler() -> None:
    v = keyword_queries(
        'Likely NO-GO: "A new social media platform to compete with Instagram, built by a solo student"'
    )
    assert v[0] == "social media instagram"
    assert all("likely" not in q and '"' not in q and "platform" not in q for q in v)


def test_search_query_falls_back_to_broader_keywords() -> None:
    urls: list[str] = []

    def fetch(url: str, source: str) -> Any:
        urls.append(url)
        broad = "query=study+rooms" in url or "q=study+rooms" in url
        if source == "hackernews":
            return HN if broad else {"hits": []}
        return GH if broad else {"items": []}

    cards = search_query(fetch, "A web app to book free study rooms on campus", enough=1)
    assert {c.source for c in cards} == {"hackernews", "github"}
    assert "query=book+study+rooms" in urls[0]  # specific first
    assert len(urls) <= 10
