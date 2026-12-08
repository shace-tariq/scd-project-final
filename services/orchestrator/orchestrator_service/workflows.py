"""M3 Orchestrator: Validate and Discover as explicit, testable state machines.

Each run is a `Run` object driven step by step by `advance()`. Steps call other modules through a
`Deps` object (HTTP in production, fakes in tests). The run pauses in AWAITING_ANSWER (clarifying
questions) or AWAITING_APPROVAL (an expensive step would go over budget) until the user responds.
Every step, tool call, model call and decision is written to the run's trace.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from idea_common.registry import rubric_set_version
from idea_common.relevance import is_relevant
from idea_common.tracing import Budget, BudgetExceeded, Tracer

SCORERS = ("demand", "competition", "feasibility", "risk")
VERDICT_ORDER = {"GO": 0, "PIVOT": 1, "NO-GO": 2, "INSUFFICIENT_EVIDENCE": 3}


class State(StrEnum):
    INTAKE = "INTAKE"
    AWAITING_ANSWER = "AWAITING_ANSWER"
    EVIDENCE = "EVIDENCE"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    DEEP_SEARCH = "DEEP_SEARCH"
    SCORING = "SCORING"
    FEATURES = "FEATURES"
    VERDICT = "VERDICT"
    CHALLENGE = "CHALLENGE"
    CARD = "CARD"
    # discover
    IDEATE = "IDEATE"
    VALIDATE_IDEAS = "VALIDATE_IDEAS"
    RANK = "RANK"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


# Allowed transitions (the state machine). advance() refuses anything else.
TRANSITIONS: dict[State, set[State]] = {
    State.INTAKE: {State.AWAITING_ANSWER, State.EVIDENCE, State.IDEATE, State.FAILED},
    State.AWAITING_ANSWER: {State.INTAKE, State.CANCELLED},
    State.EVIDENCE: {State.SCORING, State.DEEP_SEARCH, State.AWAITING_APPROVAL, State.FAILED},
    State.AWAITING_APPROVAL: {State.DEEP_SEARCH, State.SCORING, State.VALIDATE_IDEAS, State.RANK, State.CANCELLED},
    State.DEEP_SEARCH: {State.SCORING, State.FAILED},
    State.SCORING: {State.FEATURES, State.AWAITING_APPROVAL, State.FAILED},
    State.FEATURES: {State.VERDICT, State.FAILED},
    State.VERDICT: {State.CHALLENGE, State.FAILED},
    State.CHALLENGE: {State.CARD, State.FAILED},
    State.CARD: {State.DONE},
    State.IDEATE: {State.VALIDATE_IDEAS, State.FAILED},
    State.VALIDATE_IDEAS: {State.RANK, State.AWAITING_APPROVAL, State.FAILED},
    State.RANK: {State.DONE},
    State.DONE: set(),
    State.FAILED: set(),
    State.CANCELLED: set(),
}
TERMINAL = {State.DONE, State.FAILED, State.CANCELLED}
WAITING = {State.AWAITING_ANSWER, State.AWAITING_APPROVAL}


class Deps(Protocol):
    def rail(self, text: str) -> dict[str, Any]: ...
    def search(self, query: str, k: int) -> list[dict[str, Any]]: ...
    def deep_search(self, query: str) -> dict[str, Any]: ...
    def run_scorer(self, name: str, idea: str, profile: dict[str, Any], run_id: str) -> dict[str, Any]: ...
    def gate_facts(self, results: list[dict[str, Any]]) -> dict[str, Any]: ...
    def verdict(self, request: dict[str, Any]) -> dict[str, Any]: ...
    def challenge(self, idea: str, dimension: str, claim: str) -> list[dict[str, Any]]: ...
    def check(self, claims: list[dict[str, Any]]) -> list[dict[str, Any]]: ...
    def discover(self, profile: dict[str, Any], wish: str, n_ideas: int) -> dict[str, Any]: ...


class Cache(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ttl_s: int) -> None: ...


@dataclass
class MemoryCache:
    data: dict[str, str] = field(default_factory=dict)

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def set(self, key: str, value: str, ttl_s: int) -> None:
        self.data[key] = value


@dataclass
class Config:
    budgets: dict[str, dict[str, float]]
    estimates: dict[str, float]
    retries: int = 1
    timeouts_s: dict[str, float] = field(default_factory=lambda: {"scorer": 120})
    min_relevant_evidence: int = 3
    min_sim: float = 0.6
    cache_ttl_s: int = 86400


@dataclass
class Run:
    id: str
    kind: str  # validate | discover
    profile: dict[str, Any]
    idea: str = ""
    idea_id: str = ""
    version: int = 1
    wish: str = ""
    user_id: str = ""
    state: State = State.INTAKE
    budget: Budget = field(default_factory=Budget)
    tracer: Tracer | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    answers: dict[str, str] = field(default_factory=dict)
    asked: bool = False
    approval: dict[str, Any] | None = None
    approval_decision: bool | None = None
    data: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None
    created: float = field(default_factory=time.time)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def emit(self, type_: str, agent: str, message: str, **extra: Any) -> None:
        ev = {
            "seq": len(self.events) + 1,
            "ts": time.time(),
            "type": type_,
            "agent": agent,
            "message": message,
            "state": self.state.value,
            "spend_usd": round(self.budget.cost_usd, 6),
            **extra,
        }
        self.events.append(ev)

    def public(self) -> dict[str, Any]:
        return {
            "run_id": self.id,
            "kind": self.kind,
            "state": self.state.value,
            "idea_id": self.idea_id,
            "version": self.version,
            "questions": self.questions if self.state == State.AWAITING_ANSWER else [],
            "approval": self.approval if self.state == State.AWAITING_APPROVAL else None,
            "budget": self.budget.snapshot(),
            "result": self.result,
            "error": self.error,
            "events": len(self.events),
        }


def _hash(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:20]


# What each scorer depends on. Only these inputs go into its cache key, so a profile change re-runs
# feasibility only, and an idea change re-runs everything ("re-run only what changed").
SCORER_INPUTS: dict[str, tuple[str, ...]] = {
    "demand": (),
    "competition": (),
    "feasibility": ("skills", "hours_per_week", "weeks_available", "team_size", "compute", "interests"),
    "risk": (),
}

CUSTOMER_HINT = re.compile(
    r"\b(for|helps?|lets?|students?|teams?|developers?|users?|people|freelancers?|businesses|teachers?|parents?|creators?|doctors?|nurses?|shops?|owners?)\b",
    re.I,
)


class Orchestrator:
    def __init__(
        self, deps: Deps, cfg: Config, cache: Cache | None = None, tracer_factory: Callable[[str], Tracer] | None = None
    ) -> None:
        self.deps = deps
        self.cfg = cfg
        self.cache = cache or MemoryCache()
        self.runs: dict[str, Run] = {}
        self.tracer_factory = tracer_factory or (lambda rid: Tracer(run_id=rid, echo=False))
        self.pool = ThreadPoolExecutor(max_workers=16)
        self.on_finish: Callable[[Run], None] | None = None

    # ------------------------------------------------------------ lifecycle

    def create(
        self,
        kind: str,
        profile: dict[str, Any],
        idea: str = "",
        wish: str = "",
        idea_id: str = "",
        version: int = 1,
        user_id: str = "",
    ) -> Run:
        rid = "run_" + uuid.uuid4().hex[:10]
        b = self.cfg.budgets[kind]
        budget = Budget(
            max_cost_usd=b["max_cost_usd"],
            max_tokens=int(b["max_tokens"]),
            max_steps=int(b["max_steps"]),
            max_pages=int(b["max_pages"]),
        )
        run = Run(
            id=rid,
            kind=kind,
            profile=profile,
            idea=idea,
            wish=wish,
            idea_id=idea_id,
            version=version,
            user_id=user_id,
            budget=budget,
        )
        run.tracer = self.tracer_factory(rid)
        run.tracer.budget = budget
        self.runs[rid] = run
        run.emit("state", "orchestrator", f"{kind} run started")
        return run

    def start(self, run: Run, background: bool = True) -> None:
        if background:
            threading.Thread(target=self.drive, args=(run,), daemon=True).start()
        else:
            self.drive(run)

    def drive(self, run: Run) -> None:
        """Advance until the run finishes or waits for the user."""
        with run.lock:
            while run.state not in TERMINAL and run.state not in WAITING:
                try:
                    self.step(run)
                except Exception as exc:  # any unexpected failure ends the run, recorded in trace and events
                    run.error = f"{type(exc).__name__}: {exc}"
                    self._goto(run, State.FAILED, run.error)
            if self.on_finish is not None and (run.state in TERMINAL or run.state in WAITING):
                try:
                    self.on_finish(run)
                except Exception:
                    pass

    def answer(self, run: Run, answers: dict[str, str]) -> None:
        if run.state != State.AWAITING_ANSWER:
            raise ValueError("run is not waiting for an answer")
        run.answers.update(answers)
        extra = " ".join(v for v in answers.values() if v)
        run.idea = f"{run.idea}. {extra}".strip() if extra else run.idea
        run.emit("answer", "user", "answered clarifying questions", answers=answers)
        self._goto(run, State.INTAKE, "answers received")

    def approve(self, run: Run, approved: bool) -> None:
        if run.state != State.AWAITING_APPROVAL or run.approval is None:
            raise ValueError("run is not waiting for approval")
        run.approval_decision = approved
        a = run.approval
        self._trace(run, "orchestrator", "decision", tool="approval", input=a, output={"approved": approved})
        run.emit("approval", "user", "approved" if approved else "declined", action=a["action"])
        if approved:
            run.budget.raise_cap("cost_usd", run.budget.cost_usd + a["estimated_cost_usd"] + run.budget.max_cost_usd)
            run.budget.raise_cap("pages", run.budget.pages + int(a.get("pages", 0)) + run.budget.max_pages)
        self._goto(
            run,
            State(a["on_approve" if approved else "on_decline"]),
            "approval " + ("granted" if approved else "declined"),
        )

    # ------------------------------------------------------------ helpers

    def _goto(self, run: Run, new: State, why: str) -> None:
        if new not in TRANSITIONS[run.state]:
            raise RuntimeError(f"illegal transition {run.state} -> {new}")
        self._trace(
            run,
            "orchestrator",
            "decision",
            tool="transition",
            input=run.state.value,
            output={"to": new.value, "why": why},
        )
        run.state = new
        run.emit("state", "orchestrator", why)

    def _trace(self, run: Run, agent: str, kind: str, **kw: Any) -> None:
        if run.tracer:
            run.tracer.emit(agent=agent, kind=kind, **kw)

    def _ask_approval(
        self, run: Run, action: str, cost: float, pages: int, on_approve: State, on_decline: State, reason: str
    ) -> None:
        run.approval = {
            "action": action,
            "estimated_cost_usd": round(cost, 5),
            "pages": pages,
            "spent_usd": round(run.budget.cost_usd, 5),
            "budget_usd": run.budget.max_cost_usd,
            "reason": reason,
            "on_approve": on_approve.value,
            "on_decline": on_decline.value,
        }
        run.emit("approval_needed", "orchestrator", f"{action} needs approval: {reason}", approval=run.approval)
        self._goto(run, State.AWAITING_APPROVAL, f"waiting for approval of {action}")

    def _call(
        self,
        run: Run,
        agent: str,
        tool: str,
        fn: Callable[[], Any],
        timeout: float,
        kind: str = "tool_call",
        input: Any = "",
    ) -> Any:
        """Call with timeout and bounded retries; every attempt is traced."""
        last: Exception | None = None
        for attempt in range(self.cfg.retries + 1):
            started = time.perf_counter()
            fut = self.pool.submit(fn)
            try:
                out = fut.result(timeout=timeout)
                ms = int((time.perf_counter() - started) * 1000)
                self._trace(
                    run,
                    agent,
                    kind,
                    tool=tool,
                    input=input,
                    output=out if len(json.dumps(out, default=str)) < 3000 else "(large)",
                    latency_ms=ms,
                    retries=attempt,
                )
                run.budget.add(steps=1)
                return out
            except FutTimeout:
                last = TimeoutError(f"{tool} timed out after {timeout}s")
            except Exception as exc:
                last = exc
            self._trace(
                run,
                agent,
                kind,
                tool=tool,
                input=input,
                error=str(last),
                retries=attempt,
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
            run.emit("retry", agent, f"{tool} failed ({last}); attempt {attempt + 1}")
        assert last is not None
        raise last

    # ------------------------------------------------------------ the state machine

    def step(self, run: Run) -> None:
        handler = getattr(self, f"_s_{run.state.value.lower()}")
        handler(run)

    def _s_intake(self, run: Run) -> None:
        text = run.idea if run.kind == "validate" else (run.wish or "any")
        rail = self._call(run, "critic", "rail/input", lambda: self.deps.rail(text), 15, input=text[:200])
        if not rail.get("allowed", False):
            run.error = "; ".join(rail.get("reasons", ["input rejected"]))
            run.emit("blocked", "critic", run.error)
            self._goto(run, State.FAILED, "input rail blocked the request")
            return
        if run.kind == "validate":
            run.idea = rail.get("cleaned") or run.idea
            questions = []
            if not run.asked:
                if not CUSTOMER_HINT.search(run.idea):
                    questions.append("Who is the main user or customer of this idea?")
                if len(run.idea.split()) < 8:
                    questions.append("What is the one core feature it must have?")
            if questions:
                run.asked = True
                run.questions = questions
                self._trace(run, "intake", "decision", tool="clarify", input=run.idea, output=questions)
                run.emit("question", "intake", "clarifying questions: answers change the scores", questions=questions)
                self._goto(run, State.AWAITING_ANSWER, "need answers that change the result")
                return
            self._goto(run, State.EVIDENCE, "idea accepted")
        else:
            self._goto(run, State.IDEATE, "profile accepted")

    def _s_evidence(self, run: Run) -> None:
        hits = self._call(
            run,
            "evidence",
            "kb/search",
            lambda: self.deps.search(run.idea, 12),
            self.cfg.timeouts_s.get("search", 30),
            input=run.idea[:200],
        )
        relevant = [h for h in hits if is_relevant(h, self.cfg.min_sim)]
        run.data["preview_evidence"] = relevant[:5]
        run.emit("tool_call", "evidence", f"knowledge base: {len(relevant)} relevant cards", tool="kb/search")
        if len(relevant) < self.cfg.min_relevant_evidence and run.approval_decision is None:
            cost = self.cfg.estimates["deep_search_usd"]
            pages = int(self.cfg.estimates["deep_search_pages"])
            try:
                run.budget.check(cost=cost, pages=pages)
            except BudgetExceeded:
                self._ask_approval(
                    run,
                    "deep search (scouts on demand)",
                    cost,
                    pages,
                    State.DEEP_SEARCH,
                    State.SCORING,
                    f"only {len(relevant)} relevant cards; a live search of HN, GitHub and DEV costs about ${cost:.2f}, over this run's budget",
                )
                return
            self._goto(run, State.DEEP_SEARCH, "evidence thin; deep search fits the budget")
            return
        self._goto(run, State.SCORING, f"{len(relevant)} relevant cards")

    def _s_deep_search(self, run: Run) -> None:
        try:
            out = self._call(
                run, "scouts", "scouts/on-demand", lambda: self.deps.deep_search(run.idea), 180, input=run.idea[:200]
            )
        except Exception as exc:  # deep search is a bonus: score with the evidence we already have
            run.emit("fallback", "scouts", f"deep search failed, scoring with existing evidence: {exc}"[:300])
            self._goto(run, State.SCORING, "deep search failed")
            return
        run.budget.add(
            cost=self.cfg.estimates["deep_search_usd"],
            pages=int(out.get("pages", self.cfg.estimates["deep_search_pages"])),
        )
        run.emit("tool_call", "scouts", f"deep search added {out.get('added', 0)} cards", tool="scouts")
        self._goto(run, State.SCORING, "deep search done")

    def _scorer_key(self, name: str, run: Run) -> str:
        prof = {k: run.profile.get(k) for k in SCORER_INPUTS[name]}
        return "scorer:" + _hash(name, run.idea, prof, rubric_set_version())

    def _s_scoring(self, run: Run) -> None:
        est = self.cfg.estimates["score_call_usd"] * 6
        if run.approval_decision is not True:
            try:
                run.budget.check(cost=est, steps=8)
            except BudgetExceeded as exc:
                self._ask_approval(run, "scoring", est, 0, State.SCORING, State.CANCELLED, str(exc))
                return
        results: dict[str, dict[str, Any]] = {}
        todo = []
        for name in SCORERS:
            cached = self.cache.get(self._scorer_key(name, run))
            if cached:
                results[name] = json.loads(cached)
                self._trace(
                    run, f"{name}_scorer", "tool_call", tool="cache", cache_hit=True, output="cached scorer result"
                )
                run.emit("cache_hit", f"{name}_scorer", "reused cached result (inputs unchanged)")
            else:
                todo.append(name)
        for name in todo:
            run.emit("agent_start", f"{name}_scorer", "scoring started")
        futures = {
            name: self.pool.submit(
                self._call,
                run,
                f"{name}_scorer",
                f"validators/{name}",
                (lambda n=name: self.deps.run_scorer(n, run.idea, run.profile, run.id)),
                self.cfg.timeouts_s.get("scorer", 120),
                "tool_call",
                run.idea[:120],
            )
            for name in todo
        }
        for name, fut in futures.items():
            res = fut.result()
            results[name] = res
            for c in res.get("calls", []):
                cost = float(c.get("cost_usd", 0.0) or 0.0)
                tokens = int(c.get("tokens_in", 0) or 0) + int(c.get("tokens_out", 0) or 0)
                run.budget.add(cost=cost, tokens=tokens)
                self._trace(
                    run,
                    f"{name}_scorer",
                    c.get("kind", "tool_call"),
                    tool=c.get("tool"),
                    output={k: v for k, v in c.items() if k not in ("kind", "tool")},
                    tokens_in=int(c.get("tokens_in", 0) or 0),
                    tokens_out=int(c.get("tokens_out", 0) or 0),
                    cost_usd=cost,
                    model=c.get("backend"),
                )
                if c.get("fallbacks"):
                    run.emit("fallback", f"{name}_scorer", f"model fallback: {c['fallbacks'][0][:120]}")
            scores = ", ".join(f"{s['dimension']}={s.get('score')}" for s in res["scores"])
            run.emit("agent_done", f"{name}_scorer", scores, tool=f"validators/{name}")
            self.cache.set(self._scorer_key(name, run), json.dumps(res), self.cfg.cache_ttl_s)
        run.data["scorers"] = results
        self._goto(run, State.FEATURES, "all four scorers finished")

    def _s_features(self, run: Run) -> None:
        results = list(run.data["scorers"].values())
        facts = self._call(run, "features", "validators/gate-facts", lambda: self.deps.gate_facts(results), 15)
        run.data["gate_inputs"] = facts
        run.emit(
            "decision",
            "features",
            f"{facts['n_sources']} sources on {facts['n_platforms']} platforms; effort {facts['estimated_hours']:g} h",
        )
        self._goto(run, State.VERDICT, "features computed")

    def _verdict_request(self, run: Run, objections: dict[str, int] | None = None) -> dict[str, Any]:
        scores = [s for r in run.data["scorers"].values() for s in r["scores"]]
        return {
            "idea_id": run.idea_id or run.id,
            "version": run.version,
            "run_id": run.id,
            "profile": {
                "user_id": run.user_id or "anon",
                **{
                    k: v
                    for k, v in run.profile.items()
                    if k
                    in (
                        "skills",
                        "hours_per_week",
                        "weeks_available",
                        "team_size",
                        "compute",
                        "goal",
                        "interests",
                        "version",
                    )
                },
            },
            "scores": scores,
            "gate_inputs": run.data["gate_inputs"],
            "accepted_objections": objections or {},
            "rubric_version": rubric_set_version(),
        }

    def _s_verdict(self, run: Run) -> None:
        req = self._verdict_request(run)
        v = self._call(
            run,
            "verdict_engine",
            "verdict/verdict",
            lambda: self.deps.verdict(req),
            15,
            input={"idea_id": req["idea_id"]},
        )
        run.data["verdict_request"] = req
        run.data["verdict"] = v
        run.emit("decision", "verdict_engine", f"{v['verdict']} ({v['stability']}), score {v.get('score')}")
        self._goto(run, State.CHALLENGE, "first verdict computed")

    def _s_challenge(self, run: Run) -> None:
        """Skeptic objects to the weakest claim; only objections the critic accepts change scores."""
        v = run.data["verdict"]
        if v["verdict"] == "INSUFFICIENT_EVIDENCE" or not v.get("weakest_dimension"):
            self._goto(run, State.CARD, "nothing to challenge")
            return
        target = max(
            (s for s in v["scores"] if s.get("score") is not None), key=lambda s: s["score"]
        )  # the most optimistic claim
        dim = target["dimension"]
        objs = self._call(
            run,
            "skeptic",
            "ideation/challenge",
            lambda: self.deps.challenge(run.idea, dim, target.get("reason", "")),
            60,
        )
        checks = (
            self._call(
                run,
                "critic",
                "critic/check",
                lambda: self.deps.check(
                    [
                        {"id": str(i), "text": o["text"], "evidence_ids": o.get("evidence_ids", [])}
                        for i, o in enumerate(objs)
                    ]
                ),
                30,
            )
            if objs
            else []
        )
        accepted = [o for o, c in zip(objs, checks, strict=False) if c.get("supported")]
        run.data["challenge"] = {"dimension": dim, "objections": objs, "accepted": accepted}
        run.emit(
            "decision", "critic", f"skeptic raised {len(objs)} objection(s) on {dim}; critic accepted {len(accepted)}"
        )
        if accepted:
            counts: dict[str, int] = {}
            for o in accepted:
                counts[o["dimension"]] = counts.get(o["dimension"], 0) + 1
            req = self._verdict_request(run, counts)
            v2 = self._call(run, "verdict_engine", "verdict/verdict", lambda: self.deps.verdict(req), 15)
            run.data["verdict_request"] = req
            run.data["verdict"] = v2
            run.emit(
                "decision",
                "verdict_engine",
                f"after challenge: {v2['verdict']} ({v2['stability']}), score {v2.get('score')}",
            )
        self._goto(run, State.CARD, "challenge done")

    def _s_card(self, run: Run) -> None:
        v = run.data["verdict"]
        evidence: dict[str, dict[str, Any]] = {}
        for r in run.data["scorers"].values():
            for e in r.get("evidence", []):
                evidence[e["evidence_id"]] = {k: e.get(k) for k in ("name", "url", "quote", "source", "card_id")}
        totals = run.tracer.totals() if run.tracer else {}
        run.result = {
            "kind": "validate",
            "idea": run.idea,
            "verdict": v,
            "verdict_request": run.data["verdict_request"],
            "evidence": evidence,
            "challenge": run.data.get("challenge"),
            "facts": {r: run.data["scorers"][r].get("facts", {}) for r in run.data["scorers"]},
            "features": {r: run.data["scorers"][r].get("features", {}) for r in run.data["scorers"]},
            "trace": totals,
            "budget": run.budget.snapshot(),
        }
        self._goto(run, State.DONE, f"verdict card ready: {v['verdict']}")

    # ------------------------------------------------------------ discover

    def _s_ideate(self, run: Run) -> None:
        run.emit("agent_start", "ideator", "Ideator, Gap Analyst and Skeptic debate (max 3 rounds)")
        out = self._call(
            run,
            "ideation",
            "ideation/discover",
            lambda: self.deps.discover(run.profile, run.wish, int(run.data.get("n_ideas", 4))),
            self.cfg.timeouts_s.get("discover", 240),
        )
        for entry in out.get("log", []):
            self._trace(
                run, entry.get("agent", "ideation"), entry.get("kind", "decision"), tool=entry.get("tool"), output=entry
            )
            run.emit(
                entry.get("kind", "decision"),
                entry.get("agent", "ideation"),
                json.dumps({k: v for k, v in entry.items() if k not in ("agent", "kind")}, default=str)[:200],
            )
        run.data["discover"] = out
        run.emit(
            "decision", "skeptic", f"{len(out['ideas'])} ideas survived, {len(out['dropped'])} dropped with evidence"
        )
        self._goto(run, State.VALIDATE_IDEAS, "ideas proposed")

    def _s_validate_ideas(self, run: Run) -> None:
        ideas = run.data["discover"]["ideas"]
        est = self.cfg.estimates["score_call_usd"] * 6 * len(ideas)
        if run.approval_decision is None:
            try:
                run.budget.check(cost=est)
            except BudgetExceeded as exc:
                self._ask_approval(
                    run, f"validate {len(ideas)} ideas", est, 0, State.VALIDATE_IDEAS, State.RANK, str(exc)
                )
                return
        validated = []
        for idea in ideas:
            child = self.create("validate", run.profile, idea=f"{idea['title']}: {idea['pitch']}", user_id=run.user_id)
            child.asked = True  # generated ideas skip clarifying questions
            child.approval_decision = False  # and never trigger a second approval
            child.budget = Budget(max_cost_usd=1e9, max_tokens=10**9, max_steps=10**6, max_pages=10**6)
            run.emit("agent_start", "validator", f"validating '{idea['title'][:60]}'", child_run=child.id)
            self.drive(child)
            if child.result:
                run.budget.add(cost=child.budget.cost_usd, tokens=child.budget.tokens)
                validated.append(
                    {
                        "idea": idea,
                        "run_id": child.id,
                        "verdict": child.result["verdict"],
                        "evidence": child.result["evidence"],
                        "verdict_request": child.result["verdict_request"],
                    }
                )
                run.emit("agent_done", "validator", f"'{idea['title'][:40]}': {child.result['verdict']['verdict']}")
        run.data["validated"] = validated
        self._goto(run, State.RANK, "survivors validated")

    def _s_rank(self, run: Run) -> None:
        items = run.data.get("validated", [])
        items.sort(key=lambda x: (VERDICT_ORDER.get(x["verdict"]["verdict"], 9), -(x["verdict"].get("score") or 0)))
        disc = run.data.get("discover", {})
        run.result = {
            "kind": "discover",
            "ideas": [
                {
                    **x["idea"],
                    "verdict": x["verdict"],
                    "run_id": x["run_id"],
                    "evidence": x["evidence"],
                    "verdict_request": x["verdict_request"],
                    "reason": (x["verdict"].get("reasons") or [""])[0],
                }
                for x in items
            ],
            "unvalidated": [i for i in disc.get("ideas", []) if i["title"] not in {x["idea"]["title"] for x in items}],
            "dropped": disc.get("dropped", []),
            "niches": disc.get("niches", []),
            "rounds": disc.get("rounds"),
            "trace": run.tracer.totals() if run.tracer else {},
            "budget": run.budget.snapshot(),
        }
        self._goto(run, State.DONE, f"{len(items)} ideas ranked")
