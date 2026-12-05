"""M9 tests with fake KB/analyst/scorer: evidence rules, abstain on empty source, gate facts."""

from __future__ import annotations

from typing import Any

from idea_common.schemas import Dimension
from validators_service.scorers import (
    ScorerRequest,
    Settings,
    competition,
    demand,
    estimate_effort,
    feasibility,
    gate_facts,
    risk,
)

PROFILE = {
    "skills": ["python", "react"],
    "hours_per_week": 10,
    "weeks_available": 12,
    "team_size": 2,
    "compute": "laptop",
    "interests": ["students", "notes"],
}


def hit(
    cid: str, sim: float, source: str = "hackernews", kind: str = "product", quote: str = "students struggle with notes"
) -> dict[str, Any]:
    return {
        "evidence_id": f"{cid}#c0",
        "card_id": cid,
        "name": cid,
        "quote": quote,
        "source": source,
        "platforms": [source],
        "url": f"https://x/{cid}",
        "kind": kind,
        "similarity": sim,
        "score": 3,
    }


class FakeDeps:
    def __init__(self, hits: list[dict[str, Any]] | None = None, sims: list[dict[str, Any]] | None = None) -> None:
        self.hits = (
            hits
            if hits is not None
            else [
                hit("card_a", 0.8),
                hit("card_b", 0.7, "devto", "article", "I wish notes were faster"),
                hit("card_c", 0.6, "github"),
                hit("card_x", 0.2),
            ]
        )
        self.sims = (
            sims
            if sims is not None
            else [
                {
                    "card_id": "card_n",
                    "name": "Notely",
                    "one_liner": "notes app",
                    "similarity": 0.9,
                    "kind": "product",
                    "sources": [{"platform": "github", "url": "https://g/n"}],
                }
            ]
        )
        self.scored: list[Dimension] = []

    def search(self, query: str, k: int = 10, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        return [h for h in self.hits if not kinds or h["kind"] in kinds]

    def similar(self, text: str, k: int = 10, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        return self.sims

    def niche_of(self, card_id: str) -> dict[str, Any] | None:
        return {"id": "niche_01", "trend_slope": 0.2}

    def gaps(self, niche_id: str, limit: int = 20) -> list[dict[str, Any]]:
        return [
            {
                "text": "I wish it synced",
                "evidence_id": "card_g#c0",
                "card_id": "card_g",
                "card": "G",
                "url": "https://x/g",
            }
        ]

    def score(
        self,
        dimension: Dimension,
        idea: str,
        profile: dict[str, Any],
        evidence: list[dict[str, Any]],
        features: dict[str, float],
    ) -> dict[str, Any]:
        self.scored.append(dimension)
        if not evidence:
            return {"score": {"dimension": dimension.value, "abstained": True}, "backend": "none"}
        return {
            "score": {
                "dimension": dimension.value,
                "score": 4.0,
                "confidence": 0.7,
                "evidence_ids": [evidence[0]["evidence_id"]],
            },
            "backend": "local",
            "usage": {"tokens_in": 100, "tokens_out": 20, "cost_usd": 0.0},
        }


REQ = ScorerRequest(idea="A react web app that helps students organise lecture notes", profile=PROFILE)
ST = Settings(min_sim=0.5, competitor_sim=0.6, duplicate_sim=0.85, model_weight=0.6)


def test_demand_uses_only_relevant_evidence() -> None:
    r = demand(REQ, FakeDeps(), ST)
    assert r.features["n_sources"] == 3  # card_x below the similarity threshold
    assert r.features["n_platforms"] == 3
    assert r.features["complaint_count"] >= 1
    assert all(e["card_id"] != "card_x" for e in r.evidence)
    assert r.scores[0].score is not None and r.scores[0].evidence_ids


def test_model_score_is_blended_with_feature_rule() -> None:
    r = demand(REQ, FakeDeps(), ST)
    assert "blended" in r.scores[0].reason


def test_empty_source_makes_scorer_abstain() -> None:
    r = demand(REQ, FakeDeps(hits=[]), ST)
    assert r.scores[0].abstained
    assert r.features["n_sources"] == 0


def test_competition_finds_duplicate_and_scores_two_dimensions() -> None:
    r = competition(REQ, FakeDeps(), ST)
    assert [s.dimension for s in r.scores] == [Dimension.COMPETITION, Dimension.DIFFERENTIATION]
    assert r.facts["duplicate_product"] == "Notely"
    assert r.features["gap_count"] >= 1


def test_feasibility_estimates_hours_against_profile() -> None:
    r = feasibility(REQ, FakeDeps(), ST)
    assert r.facts["estimated_hours"] > 0
    assert r.features["available_hours"] == 240
    assert [s.dimension for s in r.scores] == [Dimension.FEASIBILITY, Dimension.LEARNING]


def test_effort_grows_with_missing_skills() -> None:
    a = estimate_effort("mobile app with payments", {"skills": ["flutter", "stripe"]})
    b = estimate_effort("mobile app with payments", {"skills": []})
    assert b["estimated_hours"] > a["estimated_hours"]


def test_risk_names_blockers() -> None:
    req = ScorerRequest(idea="An app that scrapes LinkedIn profiles to diagnose cancer risk for kids", profile=PROFILE)
    r = risk(req, FakeDeps(), ST)
    assert len(r.facts["risk_blockers"]) == 2
    assert "minors" in r.facts["sensitive"] and "health" in r.facts["sensitive"]


def test_gate_facts_combines_scorers() -> None:
    d = FakeDeps()
    facts = gate_facts([demand(REQ, d, ST), competition(REQ, d, ST), feasibility(REQ, d, ST), risk(REQ, d, ST)])
    assert facts["n_sources"] >= 3 and facts["n_platforms"] >= 2
    assert facts["duplicate_product"] == "Notely"
    assert facts["estimated_hours"] > 0
