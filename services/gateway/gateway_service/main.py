"""M1 API gateway + M2 application data.

The only service exposed through the Ingress. It authenticates users (JWT), keeps versioned profiles,
ideas, idea versions and verdicts in Postgres, rate-limits expensive calls, runs the input rail,
caches verdicts and proxies runs and their live events (SSE) from the orchestrator.

Auth:      POST /api/auth/register, POST /api/auth/login
Profile:   GET/PUT /api/profile                         (every change bumps the profile version)
Runs:      POST /api/validate, POST /api/discover
           GET /api/runs/{id}, GET /api/runs/{id}/events (SSE), POST /api/runs/{id}/answer|approve|replay
Ideas:     GET /api/ideas, GET /api/ideas/{id}, POST /api/ideas/{id}/challenge, POST /api/ideas/{id}/whatif,
           GET /api/ideas/{id}/compare?a=1&b=2
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections.abc import AsyncIterator
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from prometheus_client import Counter
from pydantic import BaseModel, Field
from sqlalchemy import Engine, create_engine, text

from idea_common.registry import rubric_set_version
from idea_common.sanitize import find_injections
from idea_common.service import ServiceClient, create_app

from .auth import hash_password, issue_token, read_token, verify_password
from .ratelimit import RateLimiter, redis_from_env
from .store import APP_TABLES, Store

CACHE_HITS = Counter("verdict_cache_total", "Verdict cache lookups", ["result"])
FINAL = ("DONE", "FAILED", "CANCELLED")


# ---------------------------------------------------------------- wiring


def _engine() -> Engine:
    url = os.environ.get("DATABASE_URL", "sqlite:////tmp/gateway-dev.db")
    if url.startswith("sqlite"):
        eng = create_engine(url, connect_args={"check_same_thread": False})
        from ideadb.models import metadata

        metadata.create_all(eng, tables=[t for t in APP_TABLES])
        return eng
    from ideadb import engine

    return engine()


class HttpDeps:
    def __init__(self) -> None:
        u = os.environ.get
        self.orch = ServiceClient(u("ORCHESTRATOR_URL", "http://orchestrator:8000"), timeout_s=30)
        self.verdict = ServiceClient(u("VERDICT_URL", "http://verdict:8000"))
        self.critic = ServiceClient(u("CRITIC_URL", "http://critic:8000"), timeout_s=5, retries=0)

    def start_run(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.orch.post("/runs", body)  # type: ignore[no-any-return]

    def run(self, run_id: str) -> dict[str, Any]:
        return self.orch.get(f"/runs/{run_id}")  # type: ignore[no-any-return]

    def events(self, run_id: str, after: int) -> dict[str, Any]:
        return self.orch.get(f"/runs/{run_id}/events", params={"after": after})  # type: ignore[no-any-return]

    def answer(self, run_id: str, answers: dict[str, str]) -> dict[str, Any]:
        return self.orch.post(f"/runs/{run_id}/answer", {"answers": answers})  # type: ignore[no-any-return]

    def approve(self, run_id: str, approved: bool) -> dict[str, Any]:
        return self.orch.post(f"/runs/{run_id}/approve", {"approved": approved})  # type: ignore[no-any-return]

    def replay(self, run_id: str) -> dict[str, Any]:
        return self.orch.post(f"/replay/{run_id}", {})  # type: ignore[no-any-return]

    def challenge(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.orch.post("/challenge", body)  # type: ignore[no-any-return]

    def whatif(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.verdict.post("/whatif", body)  # type: ignore[no-any-return]

    def verdict_config_version(self) -> str:
        return str(self.verdict.get("/config").get("config_version", "unknown"))

    def rail(self, text_: str) -> dict[str, Any]:
        return self.critic.post("/rail/input", {"text": text_})  # type: ignore[no-any-return]


class VerdictCache:
    """Verdicts keyed by idea text + profile + rubric set + verdict config. Redis when available."""

    def __init__(self, redis_client: Any = None, ttl_s: int = 7 * 86400) -> None:
        self.redis = redis_client
        self.ttl_s = ttl_s
        self.mem: dict[str, str] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        raw: str | None = None
        if self.redis is not None:
            try:
                raw = self.redis.get("vc:" + key)
            except Exception:
                raw = None
        raw = raw or self.mem.get(key)
        return json.loads(raw) if raw else None

    def set(self, key: str, value: dict[str, Any]) -> None:
        raw = json.dumps(value)
        self.mem[key] = raw
        if self.redis is not None:
            try:
                self.redis.setex("vc:" + key, self.ttl_s, raw)
            except Exception:
                pass


class Gateway:
    def __init__(self, store: Store, deps: Any, cache: VerdictCache, limits: tuple[RateLimiter, RateLimiter]) -> None:
        self.store = store
        self.deps = deps
        self.cache = cache
        self.heavy, self.light = limits
        self._cfg_version: tuple[float, str] = (0.0, "unknown")

    def config_version(self) -> str:
        ts, v = self._cfg_version
        if time.time() - ts > 60:
            try:
                v = self.deps.verdict_config_version()
            except Exception:
                v = v if v != "unknown" else "unknown"
            self._cfg_version = (time.time(), v)
        return v

    def cache_key(self, idea: str, profile: dict[str, Any]) -> str:
        norm = " ".join(idea.lower().split())
        prof = {k: v for k, v in profile.items() if k != "version"}
        parts = [norm, prof, rubric_set_version(), self.config_version()]
        return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def _build() -> Gateway:
    redis_client = redis_from_env()
    return Gateway(
        Store(_engine()),
        HttpDeps(),
        VerdictCache(redis_client),
        (
            RateLimiter(int(os.environ.get("RATE_LIMIT_HEAVY_PER_MIN", "10")), redis_client),
            RateLimiter(int(os.environ.get("RATE_LIMIT_PER_MIN", "120")), redis_client),
        ),
    )


def _ready() -> bool | str:
    with gw.store.engine.connect() as c:
        c.execute(text("select 1"))
    return True


app = create_app("gateway", _ready)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if o],
    allow_methods=["*"],
    allow_headers=["*"],
)
gw = _build()


# ---------------------------------------------------------------- auth and guards


def current_user(request: Request, token: str | None = Query(default=None)) -> str:
    """Bearer header, or ?token= for EventSource (which cannot set headers)."""
    header = request.headers.get("authorization", "")
    raw = header[7:] if header.lower().startswith("bearer ") else token
    if not raw:
        raise HTTPException(401, "missing token")
    try:
        uid = read_token(raw)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(401, "invalid or expired token") from exc
    if not gw.light.allow(uid):
        raise HTTPException(429, "too many requests, slow down")
    return uid


def heavy_limit(uid: str = Depends(current_user)) -> str:
    if not gw.heavy.allow("heavy:" + uid):
        raise HTTPException(429, "rate limit for validate/discover/challenge reached, try again in a minute")
    return uid


def rail(text_: str) -> str:
    """Input rail (M12). If the critic is unreachable, fall back to the local injection check (fail closed)."""
    try:
        r = gw.deps.rail(text_)
    except Exception:
        hits = find_injections(text_)
        if hits:
            raise HTTPException(422, "input rejected: it tries to instruct the system") from None
        return text_.strip()
    if not r.get("allowed"):
        raise HTTPException(422, "input rejected: " + "; ".join(r.get("reasons") or ["not allowed"]))
    return str(r.get("cleaned") or text_).strip()


def own_run(uid: str, run_id: str) -> dict[str, Any]:
    row = gw.store.run_row(run_id)
    if row is None or row["user_id"] != uid:
        raise HTTPException(404, "unknown run")
    return row


def own_idea(uid: str, idea_id: str) -> dict[str, Any]:
    idea = gw.store.idea(uid, idea_id)
    if idea is None:
        raise HTTPException(404, "unknown idea")
    return idea


def upstream(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except HTTPException:
        raise
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", 502)
        detail = "upstream error"
        resp = getattr(exc, "response", None)
        if resp is not None:
            try:
                detail = resp.json().get("detail", detail)
            except Exception:
                pass
        raise HTTPException(status if 400 <= status < 500 else 502, detail) from exc


# ---------------------------------------------------------------- auth + profile


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=128)


@app.post("/api/auth/register")
def register(body: Credentials) -> dict[str, str]:
    if gw.store.user_by_email(body.email):
        raise HTTPException(409, "email already registered")
    uid = gw.store.create_user(body.email, hash_password(body.password))
    return {"token": issue_token(uid), "user_id": uid}


@app.post("/api/auth/login")
def login(body: Credentials) -> dict[str, str]:
    user = gw.store.user_by_email(body.email)
    if not user or not verify_password(body.password, user["hash"]):
        raise HTTPException(401, "wrong email or password")
    return {"token": issue_token(user["id"]), "user_id": user["id"]}


class ProfileIn(BaseModel):
    skills: list[str] = Field(default_factory=list, max_length=40)
    hours_per_week: float = Field(default=10, ge=1, le=80)
    weeks_available: float = Field(default=12, ge=1, le=52)
    team_size: int = Field(default=1, ge=1, le=6)
    compute: str = Field(default="laptop", pattern="^(laptop|free_gpu|paid)$")
    goal: str = Field(default="portfolio", pattern="^(startup|portfolio|course_project)$")
    interests: list[str] = Field(default_factory=list, max_length=20)


@app.get("/api/profile")
def get_profile(uid: str = Depends(current_user)) -> dict[str, Any]:
    return gw.store.profile(uid)


@app.put("/api/profile")
def put_profile(body: ProfileIn, uid: str = Depends(current_user)) -> dict[str, Any]:
    data = body.model_dump()
    data["skills"] = [s.strip()[:40] for s in data["skills"] if s.strip()]
    data["interests"] = [s.strip()[:40] for s in data["interests"] if s.strip()]
    return gw.store.update_profile(uid, data)


# ---------------------------------------------------------------- runs


class ValidateIn(BaseModel):
    idea: str = Field(min_length=10, max_length=4000)
    title: str = Field(default="", max_length=120)
    refresh: bool = False  # skip the cache and score again


@app.post("/api/validate")
def validate(body: ValidateIn, uid: str = Depends(heavy_limit)) -> dict[str, Any]:
    idea = rail(body.idea)
    profile = gw.store.profile(uid)
    key = gw.cache_key(idea, profile)
    title = body.title.strip() or idea.split(".")[0][:80]
    cached = None if body.refresh else gw.cache.get(key)
    if cached:
        CACHE_HITS.labels("hit").inc()
        idea_id = gw.store.create_idea(uid, title, idea)
        run_id = "cache-" + key[:12] + "-" + idea_id[:6]
        gw.store.save_run(run_id, uid, "validate", idea_id, "DONE")
        result = {**cached, "idea_id": idea_id, "cache_hit": True}
        gw.store.set_request(idea_id, 1, cached["verdict_request"])
        gw.store.save_verdict(idea_id, 1, run_id, cached["verdict"])
        gw.store.finish_run(run_id, "DONE", result)
        return {
            "run_id": run_id,
            "kind": "validate",
            "state": "DONE",
            "idea_id": idea_id,
            "version": 1,
            "cache_hit": True,
            "result": result,
            "questions": [],
            "approval": None,
        }
    CACHE_HITS.labels("miss").inc()
    idea_id = gw.store.create_idea(uid, title, idea)
    run = upstream(
        gw.deps.start_run,
        {"kind": "validate", "profile": profile, "idea": idea, "idea_id": idea_id, "version": 1, "user_id": uid},
    )
    gw.store.save_run(run["run_id"], uid, "validate", idea_id, run["state"])
    gw.store.add_turn(idea_id, {"role": "user", "kind": "validate", "text": idea, "ts": time.time()})
    return {**run, "cache_hit": False, "cache_key": key}


class DiscoverIn(BaseModel):
    wish: str = Field(default="", max_length=1000)
    n_ideas: int = Field(default=4, ge=1, le=8)


@app.post("/api/discover")
def discover(body: DiscoverIn, uid: str = Depends(heavy_limit)) -> dict[str, Any]:
    wish = rail(body.wish) if body.wish.strip() else ""
    profile = gw.store.profile(uid)
    run = upstream(
        gw.deps.start_run,
        {"kind": "discover", "profile": profile, "wish": wish, "n_ideas": body.n_ideas, "user_id": uid},
    )
    gw.store.save_run(run["run_id"], uid, "discover", None, run["state"])
    return run


def sync_run(uid: str, row: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    """Persist a finished run once: the verdict for validate, one saved idea per result for discover."""
    state = run.get("state", "")
    if state not in FINAL:
        if row["status"] != state:
            gw.store.save_run(row["id"], uid, row["kind"], row["idea_id"], state)
        return run
    result = run.get("result")
    if not gw.store.finish_run(row["id"], state, result):
        stored = gw.store.run_row(row["id"])
        return {**run, "result": (stored or {}).get("result") or result}
    if state == "DONE" and result and row["kind"] == "validate" and row["idea_id"]:
        version = int(run.get("version") or 1)
        gw.store.set_request(row["idea_id"], version, result["verdict_request"])
        gw.store.save_verdict(row["idea_id"], version, row["id"], result["verdict"])
        gw.store.add_turn(
            row["idea_id"],
            {
                "role": "system",
                "kind": "verdict",
                "verdict": result["verdict"]["verdict"],
                "version": version,
                "ts": time.time(),
            },
        )
        if version == 1:
            profile = gw.store.profile(uid)
            gw.cache.set(gw.cache_key(result.get("idea", ""), profile), {k: result[k] for k in result if k != "trace"})
    if state == "DONE" and result and row["kind"] == "discover":
        saved = []
        for item in result.get("ideas", []):
            text_ = item.get("pitch") or item.get("one_liner") or item.get("title", "")
            iid = gw.store.create_idea(uid, item.get("title", "idea")[:120], text_, source="generated")
            if item.get("verdict_request"):
                gw.store.set_request(iid, 1, {**item["verdict_request"], "idea_id": iid})
            if item.get("verdict"):
                gw.store.save_verdict(iid, 1, item.get("run_id") or row["id"], {**item["verdict"], "idea_id": iid})
            saved.append({**item, "idea_id": iid})
        result = {**result, "ideas": saved}
        gw.store.set_run_result(row["id"], result)
        run = {**run, "result": result}
    return run


@app.get("/api/runs/{run_id}")
def run_status(run_id: str, uid: str = Depends(current_user)) -> dict[str, Any]:
    row = own_run(uid, run_id)
    if row["id"].startswith("cache-"):
        return {
            "run_id": run_id,
            "kind": "validate",
            "state": "DONE",
            "idea_id": row["idea_id"],
            "version": 1,
            "cache_hit": True,
            "result": row["result"],
            "questions": [],
            "approval": None,
        }
    return sync_run(uid, row, upstream(gw.deps.run, run_id))


@app.get("/api/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, uid: str = Depends(current_user)) -> StreamingResponse:
    """Server-sent events: each orchestrator event as `data: {...}`, then `event: done` with the final status."""
    row = own_run(uid, run_id)

    async def stream() -> AsyncIterator[str]:
        if row["id"].startswith("cache-"):
            yield "event: done\ndata: " + json.dumps({"state": "DONE", "cache_hit": True}) + "\n\n"
            return
        after, idle = 0, 0
        while not await request.is_disconnected():
            try:
                batch = await asyncio.to_thread(gw.deps.events, run_id, after)
            except Exception:
                yield 'event: error\ndata: {"message": "orchestrator unreachable"}\n\n'
                await asyncio.sleep(2)
                continue
            for ev in batch.get("events", []):
                yield "data: " + json.dumps(ev) + "\n\n"
            after += len(batch.get("events", []))
            if batch.get("done") or batch.get("state") in ("AWAITING_ANSWER", "AWAITING_APPROVAL"):
                final = await asyncio.to_thread(gw.deps.run, run_id)
                final = sync_run(uid, row, final)
                yield (
                    "event: "
                    + ("done" if batch.get("done") else "waiting")
                    + "\ndata: "
                    + json.dumps(
                        {
                            "state": final["state"],
                            "questions": final.get("questions"),
                            "approval": final.get("approval"),
                        }
                    )
                    + "\n\n"
                )
                return
            idle = idle + 1 if not batch.get("events") else 0
            if idle % 30 == 29:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


class AnswerIn(BaseModel):
    answers: dict[str, str] = Field(max_length=10)


@app.post("/api/runs/{run_id}/answer")
def answer(run_id: str, body: AnswerIn, uid: str = Depends(current_user)) -> dict[str, Any]:
    row = own_run(uid, run_id)
    clean = {k[:300]: rail(v) if len(v.strip()) >= 3 else v.strip() for k, v in body.answers.items()}
    if row["idea_id"]:
        gw.store.add_turn(row["idea_id"], {"role": "user", "kind": "answers", "answers": clean, "ts": time.time()})
    return sync_run(uid, row, upstream(gw.deps.answer, run_id, clean))


class ApproveIn(BaseModel):
    approved: bool


@app.post("/api/runs/{run_id}/approve")
def approve(run_id: str, body: ApproveIn, uid: str = Depends(current_user)) -> dict[str, Any]:
    row = own_run(uid, run_id)
    before = upstream(gw.deps.run, run_id)
    ask = before.get("approval") or {}
    gw.store.record_approval(run_id, str(ask.get("action", "unknown")), body.approved, ask.get("estimated_cost_usd"))
    return sync_run(uid, row, upstream(gw.deps.approve, run_id, body.approved))


@app.post("/api/runs/{run_id}/replay")
def replay(run_id: str, uid: str = Depends(current_user)) -> dict[str, Any]:
    own_run(uid, run_id)
    return upstream(gw.deps.replay, run_id)  # type: ignore[no-any-return]


# ---------------------------------------------------------------- ideas, history, challenge, what-if, compare


@app.get("/api/ideas")
def list_ideas(uid: str = Depends(current_user)) -> list[dict[str, Any]]:
    return gw.store.list_ideas(uid)


@app.get("/api/ideas/{idea_id}")
def get_idea(idea_id: str, uid: str = Depends(current_user)) -> dict[str, Any]:
    idea = own_idea(uid, idea_id)
    return {
        "id": idea["id"],
        "title": idea["title"],
        "source": idea["source"],
        "versions": gw.store.versions(idea_id),
        "conversation": gw.store.turns(idea_id),
    }


def _latest_with_request(idea_id: str) -> dict[str, Any]:
    for v in reversed(gw.store.versions(idea_id)):
        if v["request"] and v["verdict"]:
            return v
    raise HTTPException(409, "this idea has no finished verdict yet")


class ChallengeIn(BaseModel):
    dimension: str = Field(pattern="^(demand_pain|competition|differentiation|feasibility|risk|learning)$")
    claim: str = Field(default="", max_length=1000)


@app.post("/api/ideas/{idea_id}/challenge")
def challenge(idea_id: str, body: ChallengeIn, uid: str = Depends(heavy_limit)) -> dict[str, Any]:
    own_idea(uid, idea_id)
    base = _latest_with_request(idea_id)
    claim = rail(body.claim) if body.claim.strip() else ""
    next_version = gw.store.versions(idea_id)[-1]["version"] + 1
    req = {**base["request"], "version": next_version, "run_id": f"challenge-{idea_id[:8]}-v{next_version}"}
    out = upstream(
        gw.deps.challenge, {"idea": base["text"], "dimension": body.dimension, "claim": claim, "verdict_request": req}
    )
    change = f"challenge on {body.dimension}: {out['claim']['outcome']}"
    v = gw.store.add_version(idea_id, base["text"], change, out["verdict_request"])
    gw.store.save_verdict(idea_id, v, req["run_id"], out["verdict"])
    gw.store.add_turn(
        idea_id,
        {
            "role": "user",
            "kind": "challenge",
            "dimension": body.dimension,
            "claim": claim,
            "outcome": out["claim"]["outcome"],
            "version": v,
            "ts": time.time(),
        },
    )
    return {**out, "version": v}


class WhatIfIn(BaseModel):
    score_changes: dict[str, float] = Field(default_factory=dict)
    estimated_hours: float | None = Field(default=None, ge=0, le=5000)
    remove_risk_blockers: bool = False
    clear_duplicate: bool = False
    note: str = Field(default="", max_length=500)


def next_request(base: dict[str, Any], body: WhatIfIn, version: int) -> dict[str, Any]:
    """Same change rules as M11 apply_whatif, so the stored request reproduces the stored verdict."""
    scores = [
        {**s, "score": body.score_changes[s["dimension"]]} if s["dimension"] in body.score_changes else s
        for s in base["scores"]
    ]
    gi = dict(base["gate_inputs"])
    if body.estimated_hours is not None:
        gi["estimated_hours"] = body.estimated_hours
    if body.remove_risk_blockers:
        gi["risk_blockers"] = []
    if body.clear_duplicate:
        gi["duplicate_product"] = None
    return {**base, "version": version, "scores": scores, "gate_inputs": gi}


@app.post("/api/ideas/{idea_id}/whatif")
def whatif(idea_id: str, body: WhatIfIn, uid: str = Depends(current_user)) -> dict[str, Any]:
    own_idea(uid, idea_id)
    for d, s in body.score_changes.items():
        if not 0 <= s <= 5:
            raise HTTPException(422, f"score for {d} must be between 0 and 5")
    base = _latest_with_request(idea_id)
    next_version = gw.store.versions(idea_id)[-1]["version"] + 1
    req = {**base["request"], "version": next_version - 1}
    verdict = upstream(
        gw.deps.whatif,
        {
            "base": req,
            "score_changes": body.score_changes,
            "estimated_hours": body.estimated_hours,
            "remove_risk_blockers": body.remove_risk_blockers,
            "clear_duplicate": body.clear_duplicate,
        },
    )
    parts = [f"{d} -> {s}" for d, s in body.score_changes.items()]
    if body.estimated_hours is not None:
        parts.append(f"hours -> {body.estimated_hours:g}")
    if body.remove_risk_blockers:
        parts.append("risk blockers removed")
    if body.clear_duplicate:
        parts.append("duplicate cleared")
    change = "what-if: " + (", ".join(parts) or "no change") + (f" ({body.note})" if body.note else "")
    v = gw.store.add_version(idea_id, base["text"], change, next_request(base["request"], body, next_version))
    gw.store.save_verdict(idea_id, v, f"whatif-{idea_id[:8]}-v{v}", verdict)
    gw.store.add_turn(idea_id, {"role": "user", "kind": "whatif", "change": change, "version": v, "ts": time.time()})
    return {"version": v, "change": change, "verdict": verdict}


@app.get("/api/ideas/{idea_id}/compare")
def compare(idea_id: str, a: int, b: int, uid: str = Depends(current_user)) -> dict[str, Any]:
    own_idea(uid, idea_id)
    va, vb = gw.store.version(idea_id, a), gw.store.version(idea_id, b)
    if not va or not vb or not va["verdict"] or not vb["verdict"]:
        raise HTTPException(404, "both versions need a verdict")
    sa = {s["dimension"]: s.get("score") for s in va["verdict"]["scores"]}
    sb = {s["dimension"]: s.get("score") for s in vb["verdict"]["scores"]}
    dims = [
        {
            "dimension": d,
            "a": sa.get(d),
            "b": sb.get(d),
            "delta": None if sa.get(d) is None or sb.get(d) is None else round(sb[d] - sa[d], 2),
        }
        for d in sorted(set(sa) | set(sb))
    ]
    pick = ("verdict", "stability", "score", "confidence")
    return {
        "a": {"version": a, "change": va["change"], **{k: va["verdict"].get(k) for k in pick}},
        "b": {"version": b, "change": vb["change"], **{k: vb["verdict"].get(k) for k in pick}},
        "dimensions": dims,
        "verdict_changed": va["verdict"]["verdict"] != vb["verdict"]["verdict"],
    }
