"""M3 tests: the state machines with fake modules (no network, no models)."""

from __future__ import annotations

import time
from typing import Any

import pytest

from orchestrator_service.workflows import TRANSITIONS, Config, Orchestrator, State

DIMS = {
    "demand": ["demand_pain"],
    "competition": ["competition", "differentiation"],
    "feasibility": ["feasibility", "learning"],
    "risk": ["risk"],
}


class FakeDeps:
    def __init__(
        self, relevant: int = 5, slow: set[str] | None = None, flaky: set[str] | None = None, blocked: bool = False
    ) -> None:
        self.relevant = relevant
        self.slow = slow or set()
        self.flaky = set(flaky or set())
        self.blocked = blocked
        self.scorer_calls: list[str] = []
        self.deep = 0

    def rail(self, text: str) -> dict[str, Any]:
        return {"allowed": not self.blocked, "cleaned": text, "reasons": ["injection"] if self.blocked else []}

    def search(self, query: str, k: int) -> list[dict[str, Any]]:
        return [
            {"evidence_id": f"card_{i}#c0", "card_id": f"card_{i}", "similarity": 0.8} for i in range(self.relevant)
        ]

    def deep_search(self, query: str) -> dict[str, Any]:
        self.deep += 1
        self.relevant = 5
        return {"added": 7, "pages": 6}

    def run_scorer(self, name: str, idea: str, profile: dict[str, Any], run_id: str) -> dict[str, Any]:
        self.scorer_calls.append(name)
        if name in self.slow:
            time.sleep(0.5)
        if name in self.flaky:
            self.flaky.discard(name)
            raise ConnectionError("scorer pod restarting")
        scores = [
            {"dimension": d, "score": 4.0, "confidence": 0.8, "evidence_ids": ["card_1#c0"], "reason": "good"}
            for d in DIMS[name]
        ]
        return {
            "scorer": name,
            "scores": scores,
            "evidence": [
                {
                    "evidence_id": "card_1#c0",
                    "card_id": "card_1",
                    "source": "hackernews",
                    "platforms": ["hackernews"],
                    "quote": "q",
                    "url": "u",
                    "name": "n",
                }
            ],
            "features": {},
            "facts": {},
            "calls": [
                {
                    "kind": "llm_call",
                    "tool": "scorer/score",
                    "cost_usd": 0.0004,
                    "tokens_in": 300,
                    "tokens_out": 50,
                    "backend": "local",
                }
            ],
        }

    def gate_facts(self, results: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "n_sources": 5,
            "n_platforms": 3,
            "estimated_hours": 100,
            "risk_blockers": [],
            "duplicate_product": None,
        }

    def verdict(self, request: dict[str, Any]) -> dict[str, Any]:
        penalty = sum(request.get("accepted_objections", {}).values()) * 2.0
        return {
            "verdict": "GO",
            "stability": "STABLE",
            "score": 80.0 - penalty,
            "weakest_dimension": "competition",
            "scores": request["scores"],
            "reasons": ["ok"],
        }

    def challenge(self, idea: str, dimension: str, claim: str) -> list[dict[str, Any]]:
        return [{"dimension": dimension, "text": "Rival does this", "evidence_ids": ["card_9#c0"]}]

    def check(self, claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"id": c["id"], "supported": True} for c in claims]

    def discover(self, profile: dict[str, Any], wish: str, n_ideas: int) -> dict[str, Any]:
        ideas = [
            {
                "title": f"Idea {i}",
                "pitch": "A tool for students that does a thing well",
                "gap_evidence_ids": ["card_g#c0"],
            }
            for i in range(2)
        ]
        return {
            "ideas": ideas,
            "dropped": [{"title": "Copy", "reason": "Anki exists", "evidence_ids": ["card_a#c0"]}],
            "niches": [],
            "rounds": 2,
            "log": [{"agent": "skeptic", "kind": "decision", "round": 1}],
        }


def cfg(**over: Any) -> Config:
    c = Config(
        budgets={
            "validate": {"max_cost_usd": 0.03, "max_tokens": 40000, "max_steps": 80, "max_pages": 20},
            "discover": {"max_cost_usd": 0.1, "max_tokens": 150000, "max_steps": 400, "max_pages": 40},
        },
        estimates={"score_call_usd": 0.0008, "deep_search_usd": 0.04, "deep_search_pages": 12},
        retries=1,
        timeouts_s={"scorer": 5, "search": 5, "discover": 5},
    )
    for k, v in over.items():
        setattr(c, k, v)
    return c


PROFILE = {"skills": ["python"], "hours_per_week": 10, "weeks_available": 12, "team_size": 2, "goal": "portfolio"}
IDEA = "A web app that helps university students turn lecture slides into flashcards"


def run_validate(deps: FakeDeps, idea: str = IDEA, c: Config | None = None) -> tuple[Orchestrator, Any]:
    o = Orchestrator(deps, c or cfg())
    r = o.create("validate", PROFILE, idea=idea)
    o.drive(r)
    return o, r


def test_validate_happy_path_reaches_done_with_card() -> None:
    o, r = run_validate(FakeDeps())
    assert r.state == State.DONE
    assert r.result["verdict"]["verdict"] == "GO"
    assert set(r.data["scorers"]) == {"demand", "competition", "feasibility", "risk"}
    assert r.result["evidence"]["card_1#c0"]["url"] == "u"
    assert r.budget.cost_usd > 0 and r.tracer.records


def test_challenge_lowers_score_when_objection_accepted() -> None:
    o, r = run_validate(FakeDeps())
    assert r.result["challenge"]["accepted"]
    assert r.result["verdict"]["score"] == 78.0


def test_short_idea_gets_clarifying_questions_then_continues() -> None:
    o = Orchestrator(FakeDeps(), cfg())
    r = o.create("validate", PROFILE, idea="flashcard maker")
    o.drive(r)
    assert r.state == State.AWAITING_ANSWER and len(r.questions) == 2
    o.answer(r, {"0": "for medical students", "1": "auto-generate cards from PDFs"})
    o.drive(r)
    assert r.state == State.DONE
    assert "medical students" in r.idea


def test_thin_evidence_asks_for_approval_and_waits() -> None:
    deps = FakeDeps(relevant=1)
    o, r = run_validate(deps)
    assert r.state == State.AWAITING_APPROVAL
    assert r.approval["estimated_cost_usd"] == 0.04 and deps.deep == 0
    o.approve(r, True)
    o.drive(r)
    assert deps.deep == 1 and r.state == State.DONE


def test_declined_deep_search_continues_without_it() -> None:
    deps = FakeDeps(relevant=1)
    o, r = run_validate(deps)
    o.approve(r, False)
    o.drive(r)
    assert deps.deep == 0 and r.state == State.DONE


def test_failed_deep_search_falls_back_to_existing_evidence() -> None:
    deps = FakeDeps(relevant=1)

    def broken(idea: str) -> dict:
        raise RuntimeError("scouts down")

    deps.deep_search = broken  # type: ignore[method-assign]
    o, r = run_validate(deps)
    o.approve(r, True)
    o.drive(r)
    assert r.state == State.DONE
    assert any(e["type"] == "fallback" and "deep search failed" in e["message"] for e in r.events)


def test_scorers_run_in_parallel_with_timeout_and_retry() -> None:
    deps = FakeDeps(slow={"demand", "competition", "feasibility", "risk"}, flaky={"risk"})
    started = time.time()
    o, r = run_validate(deps)
    assert r.state == State.DONE
    assert time.time() - started < 1.8  # four 0.5 s scorers in parallel, not 2 s in a row
    assert deps.scorer_calls.count("risk") == 2  # one retry after the failure
    assert any(rec.error for rec in r.tracer.records)


def test_timeout_fails_run_cleanly() -> None:
    o, r = run_validate(FakeDeps(slow={"demand"}), c=cfg(timeouts_s={"scorer": 0.1, "search": 5}))
    assert r.state == State.FAILED and "timed out" in r.error


def test_profile_change_reruns_only_feasibility() -> None:
    deps = FakeDeps()
    o = Orchestrator(deps, cfg())
    r1 = o.create("validate", PROFILE, idea=IDEA)
    o.drive(r1)
    deps.scorer_calls.clear()
    r2 = o.create("validate", {**PROFILE, "hours_per_week": 3}, idea=IDEA)
    o.drive(r2)
    assert deps.scorer_calls == ["feasibility"]
    assert any(e["type"] == "cache_hit" for e in r2.events)


def test_input_rail_block_fails_run() -> None:
    o, r = run_validate(FakeDeps(blocked=True))
    assert r.state == State.FAILED and "injection" in r.error


def test_over_budget_scoring_waits_for_approval() -> None:
    c = cfg()
    c.budgets["validate"]["max_cost_usd"] = 0.001
    o, r = run_validate(FakeDeps(), c=c)
    assert r.state == State.AWAITING_APPROVAL and r.approval["action"] == "scoring"


def test_discover_validates_survivors_and_ranks() -> None:
    o = Orchestrator(FakeDeps(), cfg())
    r = o.create("discover", PROFILE, wish="study tools")
    o.drive(r)
    assert r.state == State.DONE
    assert len(r.result["ideas"]) == 2 and r.result["dropped"]
    assert all(i["verdict"]["verdict"] == "GO" for i in r.result["ideas"])


def test_illegal_transition_rejected() -> None:
    o = Orchestrator(FakeDeps(), cfg())
    r = o.create("validate", PROFILE, idea=IDEA)
    with pytest.raises(RuntimeError):
        o._goto(r, State.DONE, "skip everything")


def test_every_state_has_transitions_defined() -> None:
    assert set(TRANSITIONS) == set(State)
