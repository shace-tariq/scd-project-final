"""M4 scouts as a service for on-demand deep search (the scheduled runs use `python -m scouts.run` in a CronJob)."""

from __future__ import annotations

import os
from typing import Any

import httpx
from pydantic import BaseModel, Field

from idea_common.service import create_app

from .run import ToolLayerFetch
from .sources import search_query

app = create_app("scouts")


class ScoutRequest(BaseModel):
    query: str = Field(min_length=3, max_length=300)


@app.post("/scout")
def scout(req: ScoutRequest) -> dict[str, Any]:
    fetch = ToolLayerFetch(os.environ.get("TOOLS_URL", "http://tools:8000"))
    cards = search_query(fetch, req.query)
    added, error = 0, None
    kb = os.environ.get("KB_URL", "http://kb:8000")
    if cards:
        try:
            r = httpx.post(
                f"{kb}/ingest",
                json={"cards": [c.model_dump(mode="json") for c in cards], "source": "on-demand"},
                timeout=300,
            )
            r.raise_for_status()
            added = r.json()["report"]["added"]
        except httpx.HTTPError as exc:  # report it; the run continues with the evidence it has
            error = f"ingest failed: {exc}"[:300]
    return {"found": len(cards), "added": added, "pages": fetch.calls, "failures": fetch.failures, "error": error}
