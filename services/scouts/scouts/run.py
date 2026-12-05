"""Run one or more scouts through the tool layer and write idea cards as JSON lines.

python -m scouts.run --source all --out data/snapshot/cards.jsonl
python -m scouts.run --source hackernews --limit 200 --kb-url http://kb:8000   # on-demand, posts to M6
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from .sources import SOURCES

log = logging.getLogger("scouts")


class ToolLayerFetch:
    """Fetch via M5. GitHub token is attached here; M5 forwards only the authorization header."""

    def __init__(self, tools_url: str) -> None:
        self.tools_url = tools_url.rstrip("/")
        self.calls = 0
        self.failures = 0

    def __call__(self, url: str, source: str) -> Any:
        headers = {}
        if "api.github.com" in url and os.environ.get("GITHUB_TOKEN"):
            headers["authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
        self.calls += 1
        r = httpx.post(f"{self.tools_url}/fetch", json={"url": url, "source": source, "headers": headers}, timeout=90)
        if r.status_code >= 400:
            self.failures += 1
            raise RuntimeError(f"tool layer refused {url}: {r.status_code} {r.text[:200]}")
        return r.json()["body"]


def run(sources: list[str], limit: int, out: Path | None, kb_url: str | None, tools_url: str) -> dict[str, Any]:
    fetch = ToolLayerFetch(tools_url)
    report: dict[str, Any] = {"started": time.time(), "sources": {}}
    cards: dict[str, dict[str, Any]] = {}
    for name in sources:
        started = time.time()
        n = 0
        try:
            for card in SOURCES[name](fetch, limit=limit):
                if card.id not in cards:  # the same post can appear under two queries
                    n += 1
                cards[card.id] = card.model_dump(mode="json")
            status = "ok"
        except Exception as exc:  # a failing source is reported, the others still run
            log.error("source %s failed after %d cards: %s", name, n, exc)
            status = f"failed: {exc}"
        report["sources"][name] = {"cards": n, "status": status, "seconds": round(time.time() - started, 1)}
        log.info("source %s: %d cards (%s)", name, n, status)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        existing = {}
        if out.exists():
            for line in out.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    c = json.loads(line)
                    existing[c["id"]] = c
        existing.update(cards)
        out.write_text(
            "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in sorted(existing.values(), key=lambda c: c["id"])),
            encoding="utf-8",
        )
        report["written"] = len(existing)
    if kb_url:
        r = httpx.post(
            f"{kb_url.rstrip('/')}/ingest",
            json={"cards": list(cards.values()), "source": ",".join(sources)},
            timeout=600,
        )
        r.raise_for_status()
        report["ingest"] = r.json()
    report["tool_calls"] = getattr(fetch, "calls", None)
    report["tool_failures"] = getattr(fetch, "failures", None)
    return report


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="all", help="hackernews | github | devto | all")
    ap.add_argument("--limit", type=int, default=700, help="max cards per source")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--kb-url", default=os.environ.get("KB_URL"))
    ap.add_argument("--tools-url", default=os.environ.get("TOOLS_URL", "http://tools:8000"))
    args = ap.parse_args(argv)
    sources = list(SOURCES) if args.source == "all" else args.source.split(",")
    report = run(sources, args.limit, args.out, args.kb_url, args.tools_url)
    print(json.dumps(report, indent=2))
    ok = any(s["cards"] > 0 for s in report["sources"].values())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
