"""M3 Orchestrator HTTP service (internal; only the gateway calls it).

POST /runs                      start validate or discover
GET  /runs/{id}                 status, questions, approval request, result
GET  /runs/{id}/events?after=N  events as JSON (the gateway turns them into SSE)
POST /runs/{id}/answer          clarifying answers
POST /runs/{id}/approve         approve or decline an expensive step
POST /challenge                 skeptic + critic on one dimension, then a new verdict (U8)
POST /replay/{run_id}           re-run the verdict from recorded scorer results, no model or tool calls
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from fastapi import HTTPException
from pydantic import BaseModel, Field

from idea_common.service import ServiceClient, create_app
from idea_common.tracing import Tracer

from .workflows import Config, MemoryCache, Orchestrator, Run, State


def load_config() -> Config:
    path = os.environ.get("BUDGETS_CONFIG")
    if not path:
        for parent in Path(__file__).resolve().parents:
            if (parent / "config/budgets.yaml").exists():
                path = str(parent / "config/budgets.yaml")
                break
    raw = yaml.safe_load(Path(path or "/app/config/budgets.yaml").read_text())
    return Config(
        budgets={"validate": raw["validate"], "discover": raw["discover"]},
        estimates=raw["estimates"],
        retries=int(raw.get("retries", 1)),
        timeouts_s=raw.get("timeouts_s", {}),
        min_relevant_evidence=int(raw.get("min_relevant_evidence", 3)),
        min_sim=float(os.environ.get("EVIDENCE_MIN_SIM", "0.55")),
    )


class HttpDeps:
    def __init__(self) -> None:
        u = os.environ.get
        self.kb = ServiceClient(u("KB_URL", "http://kb:8000"))
        self.validators = ServiceClient(u("VALIDATORS_URL", "http://validators:8000"), timeout_s=180, retries=0)
        self.verdict_svc = ServiceClient(u("VERDICT_URL", "http://verdict:8000"))
        self.critic = ServiceClient(u("CRITIC_URL", "http://critic:8000"))
        self.ideation = ServiceClient(u("IDEATION_URL", "http://ideation:8000"), timeout_s=300, retries=0)
        self.scouts = ServiceClient(u("SCOUTS_URL", "http://scouts:8000"), timeout_s=300, retries=0)

    def rail(self, text: str) -> dict[str, Any]:
        return self.critic.post("/rail/input", {"text": text})  # type: ignore[no-any-return]

    def search(self, query: str, k: int) -> list[dict[str, Any]]:
        return self.kb.post("/search", {"query": query[:900], "k": k})  # type: ignore[no-any-return]

    def deep_search(self, query: str) -> dict[str, Any]:
        return self.scouts.post("/scout", {"query": query[:300]})  # type: ignore[no-any-return]

    def run_scorer(self, name: str, idea: str, profile: dict[str, Any], run_id: str) -> dict[str, Any]:
        return self.validators.post(f"/scorers/{name}", {"idea": idea, "profile": profile, "run_id": run_id})  # type: ignore[no-any-return]

    def gate_facts(self, results: list[dict[str, Any]]) -> dict[str, Any]:
        return self.validators.post("/gate-facts", results)  # type: ignore[no-any-return]

    def verdict(self, request: dict[str, Any]) -> dict[str, Any]:
        return self.verdict_svc.post("/verdict", request)  # type: ignore[no-any-return]

    def challenge(self, idea: str, dimension: str, claim: str) -> list[dict[str, Any]]:
        return self.ideation.post("/challenge", {"idea": idea, "dimension": dimension, "claim": claim})["objections"]  # type: ignore[no-any-return]

    def check(self, claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self.critic.post("/check", {"claims": claims})  # type: ignore[no-any-return]

    def discover(self, profile: dict[str, Any], wish: str, n_ideas: int) -> dict[str, Any]:
        return self.ideation.post("/discover", {"profile": profile, "wish": wish, "n_ideas": n_ideas})  # type: ignore[no-any-return]


def _cache() -> Any:
    url = os.environ.get("REDIS_URL")
    if not url:
        return MemoryCache()
    import redis

    r = redis.Redis.from_url(url, socket_timeout=2, decode_responses=True)

    class RedisCache:
        def get(self, key: str) -> str | None:
            try:
                return r.get(key)  # type: ignore[return-value]
            except Exception:
                return None

        def set(self, key: str, value: str, ttl_s: int) -> None:
            try:
                r.setex(key, ttl_s, value)
            except Exception:
                pass

    return RedisCache()


deps = HttpDeps()
orch = Orchestrator(deps, load_config(), _cache(), tracer_factory=lambda rid: Tracer(run_id=rid))
app = create_app("orchestrator")
_agentops = (
    ServiceClient(os.environ["AGENTOPS_URL"], timeout_s=3, retries=0) if os.environ.get("AGENTOPS_URL") else None
)


def _report(run: Run) -> None:
    if _agentops is None:
        return
    verdict = (run.result or {}).get("verdict", {}).get("verdict") if run.kind == "validate" else None
    _agentops.post(
        f"/runs/{run.id}/status",
        {"status": run.state.value, "kind": run.kind, "verdict": verdict, "cost_usd": run.budget.cost_usd},
    )


orch.on_finish = _report


class StartRun(BaseModel):
    kind: str = Field(pattern="^(validate|discover)$")
    profile: dict[str, Any] = Field(default_factory=dict)
    idea: str = ""
    wish: str = ""
    idea_id: str = ""
    version: int = 1
    user_id: str = ""
    n_ideas: int = Field(default=4, ge=1, le=8)


def _get(run_id: str) -> Run:
    run = orch.runs.get(run_id)
    if run is None:
        raise HTTPException(404, "unknown run")
    return run


@app.post("/runs")
def start(req: StartRun) -> dict[str, Any]:
    if req.kind == "validate" and len(req.idea.strip()) < 3:
        raise HTTPException(422, "idea text required")
    run = orch.create(
        req.kind,
        req.profile,
        idea=req.idea,
        wish=req.wish,
        idea_id=req.idea_id,
        version=req.version,
        user_id=req.user_id,
    )
    run.data["n_ideas"] = req.n_ideas
    orch.start(run)
    return run.public()


@app.get("/runs/{run_id}")
def status(run_id: str) -> dict[str, Any]:
    return _get(run_id).public()


@app.get("/runs/{run_id}/events")
def events(run_id: str, after: int = 0) -> dict[str, Any]:
    run = _get(run_id)
    return {
        "state": run.state.value,
        "events": run.events[after:],
        "done": run.state in (State.DONE, State.FAILED, State.CANCELLED),
    }


class Answer(BaseModel):
    answers: dict[str, str]


@app.post("/runs/{run_id}/answer")
def answer(run_id: str, body: Answer) -> dict[str, Any]:
    run = _get(run_id)
    try:
        orch.answer(run, body.answers)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    orch.start(run)
    return run.public()


class Approve(BaseModel):
    approved: bool


@app.post("/runs/{run_id}/approve")
def approve(run_id: str, body: Approve) -> dict[str, Any]:
    run = _get(run_id)
    try:
        orch.approve(run, body.approved)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    orch.start(run)
    return run.public()


class ChallengeReq(BaseModel):
    idea: str
    dimension: str
    claim: str = ""
    verdict_request: dict[str, Any]


@app.post("/challenge")
def challenge(req: ChallengeReq) -> dict[str, Any]:
    objs = deps.challenge(req.idea, req.dimension, req.claim)
    checks = (
        deps.check(
            [{"id": str(i), "text": o["text"], "evidence_ids": o.get("evidence_ids", [])} for i, o in enumerate(objs)]
        )
        if objs
        else []
    )
    accepted = [o for o, c in zip(objs, checks, strict=False) if c.get("supported")]
    # The challenged claim itself: if its own evidence does not support it, the claim is removed (counts as an accepted objection).
    claim_check = (
        deps.check(
            [
                {
                    "id": "claim",
                    "text": req.claim,
                    "evidence_ids": next(
                        (
                            s.get("evidence_ids", [])
                            for s in req.verdict_request["scores"]
                            if s["dimension"] == req.dimension
                        ),
                        [],
                    ),
                }
            ]
        )[0]
        if req.claim
        else {"supported": True}
    )
    counts = dict(req.verdict_request.get("accepted_objections") or {})
    added = len(accepted) + (0 if claim_check.get("supported") else 1)
    if added:
        counts[req.dimension] = counts.get(req.dimension, 0) + added
    new_req = {**req.verdict_request, "accepted_objections": counts}
    v = deps.verdict(new_req)
    return {
        "objections": [{**o, "accepted": o in accepted, "check": c} for o, c in zip(objs, checks, strict=False)],
        "claim": {
            "text": req.claim,
            "supported": claim_check.get("supported"),
            "reason": claim_check.get("reason"),
            "outcome": "defended" if claim_check.get("supported") and not accepted else "lowered",
        },
        "verdict": v,
        "verdict_request": new_req,
    }


@app.post("/replay/{run_id}")
def replay(run_id: str) -> dict[str, Any]:
    """Re-run the decision from the recorded scorer results (no models, no tools) and compare."""
    run = _get(run_id)
    if not run.result or run.kind != "validate":
        raise HTTPException(409, "only finished validate runs can be replayed")
    req = run.result["verdict_request"]
    again = deps.verdict(req)
    same = again["verdict"] == run.result["verdict"]["verdict"] and again.get("score") == run.result["verdict"].get(
        "score"
    )
    return {
        "run_id": run_id,
        "recorded": run.result["verdict"]["verdict"],
        "replayed": again["verdict"],
        "identical": same,
    }
