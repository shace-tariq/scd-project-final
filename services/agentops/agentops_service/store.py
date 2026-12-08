"""M13 AgenticOps store: trace records per run (JSONL on a volume), aggregates, drift reports."""

from __future__ import annotations

import json
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from idea_common.schemas import TraceRecord


@dataclass
class RunSummary:
    run_id: str
    steps: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    tokens: int = 0
    errors: int = 0
    llm_calls: int = 0
    tool_calls: int = 0
    cache_hits: int = 0
    fallbacks: int = 0
    approvals: int = 0
    injections_blocked: int = 0
    status: str = "running"
    kind: str = ""
    verdict: str | None = None
    first_ts: float = 0.0
    last_ts: float = 0.0


@dataclass
class Store:
    root: Path
    runs: dict[str, RunSummary] = field(default_factory=dict)
    agent_latency: dict[str, list[int]] = field(default_factory=lambda: defaultdict(list))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        (self.root / "traces").mkdir(parents=True, exist_ok=True)
        (self.root / "drift").mkdir(parents=True, exist_ok=True)
        for p in sorted((self.root / "traces").glob("*.jsonl")):
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._aggregate(TraceRecord.model_validate_json(line))
        status = self.root / "run_status.jsonl"
        if status.exists():
            for line in status.read_text().splitlines():
                d = json.loads(line)
                self._apply_status(d)

    def _aggregate(self, r: TraceRecord) -> None:
        s = self.runs.setdefault(r.run_id, RunSummary(run_id=r.run_id, first_ts=r.ts.timestamp()))
        s.steps += 1
        s.cost_usd += r.cost_usd
        s.latency_ms += r.latency_ms
        s.tokens += r.tokens_in + r.tokens_out
        s.errors += 1 if r.error else 0
        s.llm_calls += 1 if r.kind == "llm_call" else 0
        s.tool_calls += 1 if r.kind == "tool_call" else 0
        s.cache_hits += 1 if r.cache_hit else 0
        out = r.output or ""
        s.fallbacks += 1 if '"fallbacks": ["' in out else 0
        s.approvals += 1 if r.tool == "approval" else 0
        s.injections_blocked += 1 if (r.tool == "rail/input" and '"allowed": false' in out) else 0
        s.last_ts = r.ts.timestamp()
        if r.latency_ms:
            self.agent_latency[r.agent].append(r.latency_ms)

    def add(self, r: TraceRecord) -> None:
        with self._lock:
            with open(self.root / "traces" / f"{r.run_id}.jsonl", "a", encoding="utf-8") as fh:
                fh.write(r.model_dump_json() + "\n")
            self._aggregate(r)

    def _apply_status(self, d: dict[str, Any]) -> None:
        s = self.runs.setdefault(d["run_id"], RunSummary(run_id=d["run_id"]))
        s.status = d.get("status", s.status)
        s.kind = d.get("kind", s.kind)
        s.verdict = d.get("verdict", s.verdict)

    def set_status(self, d: dict[str, Any]) -> None:
        with self._lock:
            with open(self.root / "run_status.jsonl", "a") as fh:
                fh.write(json.dumps({**d, "ts": time.time()}) + "\n")
            self._apply_status(d)

    def trace(self, run_id: str) -> list[dict[str, Any]]:
        p = self.root / "traces" / f"{run_id}.jsonl"
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    # ------------------------------------------------------------ dashboard numbers

    def summary(self) -> dict[str, Any]:
        runs = list(self.runs.values())
        verdict_runs = [r for r in runs if r.verdict]
        lat = {
            a: {"p50": int(np.percentile(v, 50)), "p95": int(np.percentile(v, 95)), "n": len(v)}
            for a, v in sorted(self.agent_latency.items())
            if v
        }
        tool_or_cache = sum(r.tool_calls for r in runs) or 1
        return {
            "runs": len(runs),
            "verdicts": len(verdict_runs),
            "cost_per_verdict_usd": round(sum(r.cost_usd for r in verdict_runs) / len(verdict_runs), 6)
            if verdict_runs
            else 0.0,
            "total_cost_usd": round(sum(r.cost_usd for r in runs), 6),
            "latency_per_agent_ms": lat,
            "cache_hit_rate": round(sum(r.cache_hits for r in runs) / tool_or_cache, 3),
            "fallbacks": sum(r.fallbacks for r in runs),
            "approvals": sum(r.approvals for r in runs),
            "injections_blocked": sum(r.injections_blocked for r in runs),
            "errors": sum(r.errors for r in runs),
            "verdict_distribution": dict(Counter(r.verdict for r in verdict_runs)),
            "status": dict(Counter(r.status for r in runs)),
        }

    # ------------------------------------------------------------ drift

    def drift(self, coverage: dict[str, Any], window: int = 20) -> dict[str, Any]:
        """Freshness, niche coverage and verdict-distribution shift since the previous report."""
        prev_path = self.latest_drift_path()
        prev = json.loads(prev_path.read_text()) if prev_path else None
        finished = sorted((r for r in self.runs.values() if r.verdict), key=lambda r: r.last_ts)
        recent = Counter(r.verdict for r in finished[-window:])
        before = Counter(r.verdict for r in finished[-2 * window : -window])
        labels = ["GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"]

        def dist(c: Counter[str | None]) -> dict[str, float]:
            n = sum(c.values()) or 1
            return {k: round(c.get(k, 0) / n, 3) for k in labels}

        d_now, d_before = dist(recent), dist(before)  # type: ignore[arg-type]
        tvd = round(0.5 * sum(abs(d_now[k] - d_before[k]) for k in labels), 3) if before else None
        niches_now = coverage.get("by_niche", {})
        niches_prev = (prev or {}).get("coverage", {}).get("by_niche", {})
        new_niches = sorted(set(niches_now) - set(niches_prev)) if prev else []
        lost_niches = sorted(set(niches_prev) - set(niches_now)) if prev else []
        report = {
            "ts": time.time(),
            "freshness": {
                "last_fetched": coverage.get("last_fetched"),
                "newest_published": coverage.get("newest_published"),
                "share_published_last_180_days": coverage.get("share_published_last_180_days"),
            },
            "coverage": {
                "cards": coverage.get("cards"),
                "by_source": coverage.get("by_source", {}),
                "by_niche": niches_now,
            },
            "cards_change": (coverage.get("cards", 0) - (prev or {}).get("coverage", {}).get("cards", 0))
            if prev
            else None,
            "new_niches": new_niches,
            "lost_niches": lost_niches,
            "verdict_distribution": {"recent": d_now, "previous": d_before, "total_variation": tvd, "window": window},
            "alerts": [],
        }
        if tvd is not None and tvd > 0.25:
            report["alerts"].append(f"verdict distribution shifted by {tvd:.2f} (total variation)")
        if (coverage.get("share_published_last_180_days") or 0) < 0.3:
            report["alerts"].append("less than 30% of cards were published in the last 180 days")
        if lost_niches:
            report["alerts"].append(f"niches disappeared: {', '.join(lost_niches)}")
        path = (
            self.root
            / "drift"
            / f"drift-{int(report['ts'] * 1000)}-{len(list((self.root / 'drift').glob('drift-*.json'))):05d}.json"
        )
        path.write_text(json.dumps(report, indent=2))
        report["path"] = str(path)
        return report

    def latest_drift_path(self) -> Path | None:
        files = sorted((self.root / "drift").glob("drift-*.json"))
        return files[-1] if files else None
