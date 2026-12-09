"""M10 Scoring Model service: POST /score, GET /rubrics, GET /stats."""

from __future__ import annotations

from typing import Any

from prometheus_client import Counter

from idea_common.registry import rubric_set_version, rubrics
from idea_common.service import create_app

from .scoring import Scorer, ScoreRequest, ScoreResponse

BACKEND = Counter("scorer_backend_total", "Scores by backend", ["backend", "dimension"])
FALLBACKS = Counter("scorer_fallbacks_total", "Backend fallbacks", ["dimension"])

scorer = Scorer.from_env()
app = create_app("scorer", lambda: True if rubrics() else "no rubrics loaded")


@app.post("/score", response_model=ScoreResponse)
def score(req: ScoreRequest) -> ScoreResponse:
    resp = scorer.score(req)
    BACKEND.labels(resp.backend, req.dimension.value).inc()
    if resp.fallbacks:
        FALLBACKS.labels(req.dimension.value).inc(len(resp.fallbacks))
    return resp


@app.get("/rubrics")
def list_rubrics() -> dict[str, Any]:
    return {
        "set": rubric_set_version(),
        "rubrics": {k: {"ref": r.ref, "sha": r.sha, "features": r.features} for k, r in rubrics().items()},
    }


@app.get("/stats")
def stats() -> dict[str, Any]:
    return {
        **scorer.stats,
        "local": scorer.local.name if scorer.local else None,
        "hosted": scorer.hosted.name if scorer.hosted else None,
    }
