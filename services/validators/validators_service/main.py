"""M9 Validation agents service: POST /scorers/{name}, POST /gate-facts, GET /scorers."""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import HTTPException

from idea_common.schemas import Dimension
from idea_common.service import ServiceClient, create_app

from .scorers import REGISTRY, SCORERS, ScorerRequest, ScorerResult, Settings, gate_facts


class HttpDeps:
    """Calls M6 (kb), M7 (analyst) and M10 (scorer) over HTTP with timeouts and retries."""

    def __init__(self) -> None:
        # One attempt with a long timeout: a timed-out KB search keeps running inside kb, so retrying it only
        # queues more work behind it (3 x 30s retries used to turn one slow search into a 500 for the scorer).
        self.kb = ServiceClient(
            os.environ.get("KB_URL", "http://kb:8000"),
            timeout_s=float(os.environ.get("KB_TIMEOUT_S", "60")),
            retries=0,
        )
        self.analyst = ServiceClient(os.environ.get("ANALYST_URL", "http://analyst:8000"), timeout_s=30)
        self.scorer = ServiceClient(
            os.environ.get("SCORER_URL", "http://scorer:8000"),
            timeout_s=float(os.environ.get("SCORER_TIMEOUT_S", "90")),
            retries=1,
        )

    def search(self, query: str, k: int = 10, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        return self.kb.post("/search", {"query": query[:900], "k": k, "filters": {"kinds": kinds} if kinds else {}})  # type: ignore[no-any-return]

    def similar(self, text: str, k: int = 10, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        return self.kb.post("/similar", {"text": text[:900], "k": k, "kinds": kinds})  # type: ignore[no-any-return]

    def niche_of(self, card_id: str) -> dict[str, Any] | None:
        try:
            return self.analyst.get(f"/niche-of/{card_id}")  # type: ignore[no-any-return]
        except Exception:
            return None

    def gaps(self, niche_id: str, limit: int = 20) -> list[dict[str, Any]]:
        try:
            return self.analyst.get(f"/gaps?niche={niche_id}&limit={limit}")  # type: ignore[no-any-return]
        except Exception:
            return []

    def score(
        self,
        dimension: Dimension,
        idea: str,
        profile: dict[str, Any],
        evidence: list[dict[str, Any]],
        features: dict[str, float],
    ) -> dict[str, Any]:
        body = {
            "dimension": dimension.value,
            "idea": idea,
            "profile": profile,
            "features": features,
            "evidence": [
                {"evidence_id": e["evidence_id"], "quote": e["quote"], "source": e["source"]} for e in evidence
            ],
        }
        return self.scorer.post("/score", body)  # type: ignore[no-any-return]


deps = HttpDeps()
settings = Settings()
app = create_app("validators")


@app.get("/scorers")
def list_scorers() -> dict[str, list[str]]:
    return {"scorers": list(SCORERS)}


@app.post("/scorers/{name}", response_model=ScorerResult)
def run_scorer(name: str, req: ScorerRequest) -> ScorerResult:
    fn = REGISTRY.get(name)
    if fn is None:
        raise HTTPException(404, f"unknown scorer {name}")
    try:
        return fn(req, deps, settings)
    except httpx.HTTPStatusError as exc:  # say which dependency failed instead of a bare 500
        detail = exc.response.text[:300] if exc.response is not None else ""
        raise HTTPException(
            502, f"{name} scorer: {exc.request.url.path} returned {exc.response.status_code}: {detail}"
        ) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(504, f"{name} scorer: {exc.request.url} timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"{name} scorer: {type(exc).__name__}: {exc}") from exc


@app.post("/gate-facts")
def facts(results: list[ScorerResult]) -> dict[str, Any]:
    return gate_facts(results)
