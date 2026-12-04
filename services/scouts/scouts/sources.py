"""M4 scouts: turn official API responses into idea cards. All network access goes through M5."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

from idea_common.schemas import IdeaCard

log = logging.getLogger("scouts")

Fetch = Callable[[str, str], Any]  # (url, source) -> parsed JSON body

GITHUB_TOPICS = [
    "saas",
    "productivity",
    "developer-tools",
    "education",
    "fintech",
    "health",
    "self-hosted",
    "ai-agents",
    "llm",
    "no-code",
    "analytics",
    "automation",
    "e-commerce",
    "chatbot",
    "privacy",
    "open-source-alternative",
    "notes",
    "personal-finance",
    "accessibility",
    "climate",
]
DEVTO_TAGS = ["showdev", "sideprojects", "startup", "saas", "buildinpublic"]
HN_PAIN_QUERIES = ["is there a tool", "I wish there was", "frustrated with", "looking for an app", "alternative to"]


def card_id(source: str, url: str) -> str:
    return "card_" + hashlib.sha1(f"{source}|{url}".encode()).hexdigest()[:10]


def _today() -> date:
    return datetime.now(UTC).date()


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _split_title(title: str) -> tuple[str, str]:
    """'Show HN: Foo – a tool for X' -> ('Foo', 'a tool for X')."""
    t = re.sub(r"^(Show|Launch|Ask) HN:\s*", "", title, flags=re.IGNORECASE)
    parts = re.split(r"\s+[–—-]\s+|:\s+", t, maxsplit=1)
    name = parts[0].strip()[:80]
    summary = parts[1].strip() if len(parts) > 1 else t
    return name, summary


# ---------------------------------------------------------------- Hacker News (Algolia API)


def hackernews(fetch: Fetch, limit: int = 900) -> Iterator[IdeaCard]:
    """Show HN and Launch HN posts (products) plus Ask HN posts that describe a pain (complaints)."""
    seen = 0
    before: int | None = None
    # Products: newest Show HN / Launch HN posts. Complaints (Ask HN) are collected after, outside the limit.
    while seen < limit:
        url = "https://hn.algolia.com/api/v1/search_by_date?tags=(show_hn,launch_hn)&hitsPerPage=200&numericFilters=points>2"
        if before:
            url += f",created_at_i<{before}"
        body = fetch(url, "hackernews")
        hits = body.get("hits", [])
        if not hits:
            break
        for h in hits:
            title = _clean(h.get("title"))
            if not title:
                continue
            name, summary = _split_title(title)
            link = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            text = _clean(f"{title}. {h.get('story_text') or ''}")[:4000]
            yield IdeaCard(
                id=card_id("hackernews", link),
                name=name,
                summary=summary,
                problem="",
                source="hackernews",
                url=link,
                published_at=datetime.fromtimestamp(h["created_at_i"], UTC).date(),
                fetched_at=_today(),
                text=text,
                kind="product",
                score=int(h.get("points") or 0),
            )
            seen += 1
            if seen >= limit:
                break
        before = min(h["created_at_i"] for h in hits)

    for q in HN_PAIN_QUERIES:
        body = fetch(
            f"https://hn.algolia.com/api/v1/search?query={q.replace(' ', '%20')}&tags=ask_hn&hitsPerPage=60",
            "hackernews",
        )
        for h in body.get("hits", []):
            title = _clean(h.get("title"))
            if not title:
                continue
            link = f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            text = _clean(f"{title}. {h.get('story_text') or ''}")[:4000]
            yield IdeaCard(
                id=card_id("hackernews", link),
                name=_split_title(title)[0],
                summary=title,
                problem=text[:300],
                source="hackernews",
                url=link,
                published_at=datetime.fromtimestamp(h["created_at_i"], UTC).date(),
                fetched_at=_today(),
                text=text,
                kind="complaint",
                score=int(h.get("points") or 0),
            )


# ---------------------------------------------------------------- GitHub (REST search API)


def github(fetch: Fetch, limit: int = 700) -> Iterator[IdeaCard]:
    per_topic = max(30, limit // len(GITHUB_TOPICS) + 1)
    seen = 0
    for topic in GITHUB_TOPICS:
        got = 0
        for page in (1, 2):
            url = f"https://api.github.com/search/repositories?q=topic:{topic}+stars:>30+pushed:>2025-01-01&sort=stars&order=desc&per_page=50&page={page}"
            try:
                body = fetch(url, "github")
            except Exception as exc:  # one failing topic must not stop the scout
                log.warning("github topic %s failed: %s", topic, exc)
                break
            items = body.get("items", [])
            for it in items:
                desc = _clean(it.get("description"))
                if not desc:
                    continue
                topics = it.get("topics") or []
                yield IdeaCard(
                    id=card_id("github", it["html_url"]),
                    name=it.get("name") or it["full_name"],
                    summary=desc[:300],
                    source="github",
                    url=it["html_url"],
                    niche_tags=[t for t in topics][:8],
                    published_at=(it.get("created_at") or "")[:10] or None,
                    fetched_at=_today(),
                    text=_clean(f"{it.get('name')}: {desc}. Topics: {', '.join(topics)}")[:4000],
                    kind="repo",
                    score=int(it.get("stargazers_count") or 0),
                )
                got += 1
                seen += 1
                if got >= per_topic or seen >= limit:
                    break
            if got >= per_topic or seen >= limit or len(items) < 50:
                break
        if seen >= limit:
            return


# ---------------------------------------------------------------- DEV Community (Forem API)


def devto(fetch: Fetch, limit: int = 500) -> Iterator[IdeaCard]:
    per_tag = max(50, limit // len(DEVTO_TAGS) + 1)
    seen = 0
    for tag in DEVTO_TAGS:
        got = 0
        for page in (1, 2, 3):
            try:
                items = fetch(f"https://dev.to/api/articles?tag={tag}&per_page=100&page={page}&top=365", "devto")
            except Exception as exc:
                log.warning("devto tag %s failed: %s", tag, exc)
                break
            if not items:
                break
            for a in items:
                title = _clean(a.get("title"))
                desc = _clean(a.get("description"))
                if not title:
                    continue
                yield IdeaCard(
                    id=card_id("devto", a["url"]),
                    name=title[:80],
                    summary=desc[:300] or title,
                    source="devto",
                    url=a["url"],
                    niche_tags=list(a.get("tag_list") or [])[:8],
                    published_at=(a.get("published_at") or "")[:10] or None,
                    fetched_at=_today(),
                    text=_clean(f"{title}. {desc}")[:4000],
                    kind="article",
                    score=int(a.get("positive_reactions_count") or 0),
                )
                got += 1
                seen += 1
                if got >= per_tag or seen >= limit:
                    break
            if got >= per_tag or seen >= limit:
                break
        if seen >= limit:
            return


SOURCES: dict[str, Callable[..., Iterator[IdeaCard]]] = {"hackernews": hackernews, "github": github, "devto": devto}


# ---------------------------------------------------------------- on-demand search (deep search)


def search_query(fetch: Fetch, query: str, limit: int = 40) -> list[IdeaCard]:
    """Query-based search used when the knowledge base is thin for an idea (orchestrator deep search)."""
    from urllib.parse import quote_plus

    q = quote_plus(" ".join(query.split()[:12]))
    cards: list[IdeaCard] = []
    try:
        body = fetch(f"https://hn.algolia.com/api/v1/search?query={q}&tags=story&hitsPerPage=30", "hackernews")
        for h in body.get("hits", []):
            title = _clean(h.get("title"))
            if not title:
                continue
            link = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            kind = "complaint" if title.lower().startswith("ask hn") else "product"
            cards.append(
                IdeaCard(
                    id=card_id("hackernews", link),
                    name=_split_title(title)[0],
                    summary=_split_title(title)[1],
                    source="hackernews",
                    url=link,
                    published_at=datetime.fromtimestamp(h["created_at_i"], UTC).date(),
                    fetched_at=_today(),
                    text=_clean(f"{title}. {h.get('story_text') or ''}")[:4000],
                    kind=kind,
                    score=int(h.get("points") or 0),
                )
            )
    except Exception as exc:
        log.warning("hn search failed: %s", exc)
    try:
        body = fetch(f"https://api.github.com/search/repositories?q={q}&sort=stars&per_page=20", "github")
        for it in body.get("items", []):
            desc = _clean(it.get("description"))
            if desc:
                cards.append(
                    IdeaCard(
                        id=card_id("github", it["html_url"]),
                        name=it.get("name") or it["full_name"],
                        summary=desc[:300],
                        source="github",
                        url=it["html_url"],
                        niche_tags=(it.get("topics") or [])[:8],
                        published_at=(it.get("created_at") or "")[:10] or None,
                        fetched_at=_today(),
                        text=_clean(f"{it.get('name')}: {desc}")[:4000],
                        kind="repo",
                        score=int(it.get("stargazers_count") or 0),
                    )
                )
    except Exception as exc:
        log.warning("github search failed: %s", exc)
    return cards[:limit]
