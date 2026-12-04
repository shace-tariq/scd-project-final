"""M8 HTTP service: POST /discover (debate), POST /challenge (skeptic objections for one claim)."""

from __future__ import annotations

import os
from typing import Any

from idea_common.llm import hosted_from_env
from idea_common.service import ServiceClient, create_app

from .debate import ChallengeRequest, DiscoverRequest, DiscoverResult, Settings, challenge_objections, run_debate


class HttpDeps:
    def __init__(self) -> None:
        self.kb = ServiceClient(os.environ.get("KB_URL", "http://kb:8000"))
        self.analyst = ServiceClient(os.environ.get("ANALYST_URL", "http://analyst:8000"))
        self.critic = ServiceClient(os.environ.get("CRITIC_URL", "http://critic:8000"))

    def match_niches(self, interests: list[str], skills: list[str], wish: str, limit: int) -> list[dict[str, Any]]:
        return self.analyst.post("/match", {"interests": interests, "skills": skills, "wish": wish, "limit": limit})  # type: ignore[no-any-return]

    def gaps(self, niche_id: str, limit: int) -> list[dict[str, Any]]:
        return self.analyst.get(f"/gaps?niche={niche_id}&limit={limit}")  # type: ignore[no-any-return]

    def search(self, query: str, k: int, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        return self.kb.post("/search", {"query": query[:900], "k": k, "filters": {"kinds": kinds} if kinds else {}})  # type: ignore[no-any-return]

    def similar(self, text: str, k: int) -> list[dict[str, Any]]:
        return self.kb.post("/similar", {"text": text[:900], "k": k, "kinds": ["product", "repo"]})  # type: ignore[no-any-return]

    def check(self, claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self.critic.post("/check", {"claims": claims})  # type: ignore[no-any-return]


deps = HttpDeps()
model = hosted_from_env()
settings = Settings(
    min_sim=float(os.environ.get("EVIDENCE_MIN_SIM", "0.55")),
    defeat_sim=float(os.environ.get("DEFEAT_MIN_SIM", "0.86")),
)
app = create_app("ideation")


@app.post("/discover", response_model=DiscoverResult)
def discover(req: DiscoverRequest) -> DiscoverResult:
    return run_debate(req, deps, model, settings)


@app.post("/challenge")
def challenge(req: ChallengeRequest) -> dict[str, Any]:
    return {"objections": challenge_objections(req, deps, model, settings)}
