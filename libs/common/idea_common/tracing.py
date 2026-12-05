"""Trace records and budgets (M13). Every agent step, tool call and model call goes through here.

Records are written as JSON lines to stdout (collected by Kubernetes), optionally to a local
file, and sent to the AgenticOps service when AGENTOPS_URL is set. Sending never blocks or
fails the caller: tracing problems are logged and swallowed.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from .schemas import TraceRecord

log = logging.getLogger("trace")


class BudgetExceeded(Exception):
    """Raised when a run would go over one of its caps. The orchestrator turns this into an approval request."""

    def __init__(self, kind: str, used: float, cap: float, needed: float = 0.0) -> None:
        super().__init__(f"budget exceeded: {kind} used={used:g} cap={cap:g} needed={needed:g}")
        self.kind = kind
        self.used = used
        self.cap = cap
        self.needed = needed


@dataclass
class Budget:
    max_cost_usd: float = 0.05
    max_tokens: int = 60_000
    max_steps: int = 120
    max_pages: int = 40
    cost_usd: float = 0.0
    tokens: int = 0
    steps: int = 0
    pages: int = 0

    def check(self, *, cost: float = 0.0, tokens: int = 0, steps: int = 0, pages: int = 0) -> None:
        if self.cost_usd + cost > self.max_cost_usd:
            raise BudgetExceeded("cost_usd", self.cost_usd, self.max_cost_usd, cost)
        if self.tokens + tokens > self.max_tokens:
            raise BudgetExceeded("tokens", self.tokens, self.max_tokens, tokens)
        if self.steps + steps > self.max_steps:
            raise BudgetExceeded("steps", self.steps, self.max_steps, steps)
        if self.pages + pages > self.max_pages:
            raise BudgetExceeded("pages", self.pages, self.max_pages, pages)

    def add(self, *, cost: float = 0.0, tokens: int = 0, steps: int = 0, pages: int = 0) -> None:
        self.cost_usd += cost
        self.tokens += tokens
        self.steps += steps
        self.pages += pages

    def raise_cap(self, kind: str, new_cap: float) -> None:
        setattr(self, f"max_{kind}", type(getattr(self, f"max_{kind}"))(new_cap))

    def snapshot(self) -> dict[str, float]:
        return {
            "cost_usd": round(self.cost_usd, 6),
            "max_cost_usd": self.max_cost_usd,
            "tokens": self.tokens,
            "max_tokens": self.max_tokens,
            "steps": self.steps,
            "max_steps": self.max_steps,
            "pages": self.pages,
            "max_pages": self.max_pages,
        }


@dataclass
class Tracer:
    """One tracer per run. Thread safe; step ids are unique within the run."""

    run_id: str
    agentops_url: str | None = field(default_factory=lambda: os.environ.get("AGENTOPS_URL"))
    file_path: str | None = field(default_factory=lambda: os.environ.get("TRACE_FILE"))
    echo: bool = field(default_factory=lambda: os.environ.get("TRACE_STDOUT", "1") == "1")
    budget: Budget = field(default_factory=Budget)
    records: list[TraceRecord] = field(default_factory=list)
    _ids: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def next_id(self) -> int:
        with self._lock:
            return next(self._ids)

    def emit(self, **kw: Any) -> TraceRecord:
        kw.setdefault("step_id", self.next_id())
        kw.setdefault("ts", datetime.now(UTC))
        for key in ("input", "output"):
            if key in kw and not isinstance(kw[key], str):
                kw[key] = json.dumps(kw[key], default=str)[:4000]
        rec = TraceRecord(run_id=self.run_id, **kw)
        with self._lock:
            self.records.append(rec)
        self._ship(rec)
        return rec

    def _ship(self, rec: TraceRecord) -> None:
        line = rec.model_dump_json()
        if self.echo:
            print(line, file=sys.stdout, flush=True)
        if self.file_path:
            try:
                with open(self.file_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError as exc:
                log.warning("trace file write failed: %s", exc)
        if self.agentops_url:
            try:
                httpx.post(
                    f"{self.agentops_url}/trace", content=line, headers={"content-type": "application/json"}, timeout=2
                )
            except httpx.HTTPError as exc:
                log.warning("trace ship failed: %s", exc)

    @contextmanager
    def step(
        self, agent: str, kind: str = "decision", *, tool: str | None = None, parent: int | None = None, input: Any = ""
    ) -> Iterator[dict[str, Any]]:
        """Time a step; the body fills ctx['output'], ctx['tokens_in'] etc. Errors are recorded and re-raised."""
        ctx: dict[str, Any] = {"step_id": self.next_id()}
        started = time.perf_counter()
        error: str | None = None
        try:
            yield ctx
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self.emit(
                step_id=ctx["step_id"],
                parent_step=parent,
                agent=agent,
                kind=kind,
                tool=tool,
                input=input,
                output=ctx.get("output", ""),
                tokens_in=int(ctx.get("tokens_in", 0)),
                tokens_out=int(ctx.get("tokens_out", 0)),
                cost_usd=float(ctx.get("cost_usd", 0.0)),
                latency_ms=int((time.perf_counter() - started) * 1000),
                retries=int(ctx.get("retries", 0)),
                model=ctx.get("model"),
                cache_hit=bool(ctx.get("cache_hit", False)),
                error=error or ctx.get("error"),
            )

    def totals(self) -> dict[str, float]:
        with self._lock:
            recs = list(self.records)
        return {
            "steps": len(recs),
            "cost_usd": round(sum(r.cost_usd for r in recs), 6),
            "tokens": sum(r.tokens_in + r.tokens_out for r in recs),
            "llm_calls": sum(1 for r in recs if r.kind == "llm_call"),
            "tool_calls": sum(1 for r in recs if r.kind == "tool_call"),
            "errors": sum(1 for r in recs if r.error),
        }
