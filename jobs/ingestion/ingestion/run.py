"""M6i ingestion job: snapshot or scout output -> dedupe -> chunk -> embed -> Postgres/pgvector, then tell M6 and M7.

    python -m ingestion.run --file data/snapshot/cards.jsonl
Repeatable: running it twice adds nothing the second time (cards upsert by id and dedupe key).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

import httpx

from ideadb import engine, upgrade_head
from kbcore.store import ingest, read_jsonl, stats
from kbcore.text import get_embedder

log = logging.getLogger("ingestion")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", type=Path, action="append", required=True, help="JSONL card file(s)")
    ap.add_argument("--source", default="snapshot")
    ap.add_argument("--batch", type=int, default=500)
    ap.add_argument("--migrate", action="store_true", help="apply migrations first")
    ap.add_argument("--kb-url", default=os.environ.get("KB_URL"))
    ap.add_argument("--analyst-url", default=os.environ.get("ANALYST_URL"))
    args = ap.parse_args(argv)

    if args.migrate:
        upgrade_head()
    cards = [c for f in args.file for c in read_jsonl(f)]
    emb = get_embedder()
    log.info("ingesting %d cards with %s", len(cards), emb.name)
    totals = {"received": 0, "added": 0, "updated": 0, "dropped": 0, "chunks": 0}
    for i in range(0, len(cards), args.batch):
        rep = ingest(engine(), cards[i : i + args.batch], emb, args.source)
        for k in totals:
            totals[k] += getattr(rep, k)
        log.info("batch %d: %s", i // args.batch, rep.__dict__)
    result = {"totals": totals, "kb": stats(engine())}
    for name, url, path in (("analyst", args.analyst_url, "/recompute"), ("kb", args.kb_url, "/reload")):
        if url:
            try:
                r = httpx.post(url.rstrip("/") + path, timeout=600)
                result[f"{name}_notify"] = r.status_code
            except httpx.HTTPError as exc:
                log.warning("could not notify %s: %s", name, exc)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
