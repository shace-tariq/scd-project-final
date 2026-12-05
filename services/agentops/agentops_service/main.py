"""M13 AgenticOps service: traces, run summaries, dashboard, registry, drift reports, Prometheus metrics."""

from __future__ import annotations

import html
import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from prometheus_client import Gauge

from idea_common.registry import prompts, rubric_set_version, rubrics
from idea_common.schemas import TraceRecord
from idea_common.service import ServiceClient, create_app

from .store import Store

store = Store(Path(os.environ.get("TRACE_DIR", "/tmp/agentops")))
app = create_app("agentops")

G_COST = Gauge("agentops_cost_per_verdict_usd", "Average cost per verdict")
G_CACHE = Gauge("agentops_cache_hit_rate", "Cache hits per tool call")
G_FALLBACK = Gauge("agentops_fallbacks", "Model fallbacks")
G_APPROVALS = Gauge("agentops_approvals", "Approvals requested and answered")
G_INJ = Gauge("agentops_injections_blocked", "Blocked injection attempts (input rail + tool layer)")
G_LAT = Gauge("agentops_agent_latency_p95_ms", "p95 latency per agent", ["agent"])


def _tool_stats() -> dict[str, Any]:
    url = os.environ.get("TOOLS_URL")
    if not url:
        return {}
    try:
        return ServiceClient(url, timeout_s=3, retries=0).get("/stats")  # type: ignore[no-any-return]
    except Exception:
        return {}


def full_summary() -> dict[str, Any]:
    s = store.summary()
    tools = _tool_stats()
    s["tool_layer"] = tools
    s["injections_blocked_total"] = s["injections_blocked"] + int(tools.get("injections_blocked", 0))
    G_COST.set(s["cost_per_verdict_usd"])
    G_CACHE.set(s["cache_hit_rate"])
    G_FALLBACK.set(s["fallbacks"])
    G_APPROVALS.set(s["approvals"])
    G_INJ.set(s["injections_blocked_total"])
    for agent, v in s["latency_per_agent_ms"].items():
        G_LAT.labels(agent).set(v["p95"])
    return s


@app.post("/trace")
async def trace(request: Request) -> dict[str, str]:
    body = await request.body()
    try:
        rec = TraceRecord.model_validate_json(body)
    except Exception as exc:
        raise HTTPException(422, f"invalid trace record: {exc}") from exc
    store.add(rec)
    return {"status": "ok"}


@app.post("/runs/{run_id}/status")
def run_status(run_id: str, body: dict[str, Any]) -> dict[str, str]:
    store.set_status({"run_id": run_id, **body})
    return {"status": "ok"}


@app.get("/runs/{run_id}/trace")
def get_trace(run_id: str) -> list[dict[str, Any]]:
    return store.trace(run_id)


@app.get("/runs")
def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    runs = sorted(store.runs.values(), key=lambda r: -r.last_ts)[:limit]
    return [r.__dict__ for r in runs]


@app.get("/summary")
def summary() -> dict[str, Any]:
    return full_summary()


@app.get("/registry")
def registry() -> dict[str, Any]:
    return {
        "rubric_set": rubric_set_version(),
        "rubrics": {k: {"ref": r.ref, "sha": r.sha} for k, r in rubrics().items()},
        "prompts": {k: {"version": v["version"], "sha": v["sha"]} for k, v in prompts().items()},
    }


@app.post("/drift")
def drift(body: dict[str, Any] | None = None) -> dict[str, Any]:
    coverage = (body or {}).get("coverage")
    if coverage is None:
        try:
            coverage = ServiceClient(os.environ.get("KB_URL", "http://kb:8000"), timeout_s=30).get("/coverage")
        except Exception as exc:
            raise HTTPException(503, f"kb coverage unavailable: {exc}") from exc
    return store.drift(coverage)


@app.get("/drift/latest")
def drift_latest() -> dict[str, Any]:
    p = store.latest_drift_path()
    if p is None:
        raise HTTPException(404, "no drift report yet")
    return json.loads(p.read_text())  # type: ignore[no-any-return]


@app.post("/evals")
def add_eval(body: dict[str, Any]) -> dict[str, Any]:
    """Store one evaluation-harness report (from the eval Job or Jenkins)."""
    d = store.root / "evals"
    d.mkdir(exist_ok=True)
    path = d / f"eval-{time.strftime('%Y%m%dT%H%M%S')}-{len(list(d.glob('eval-*.json'))):04d}.json"
    path.write_text(json.dumps(body, indent=2))
    return {"stored": path.name}


@app.get("/evals/latest")
def latest_eval() -> dict[str, Any]:
    files = sorted((store.root / "evals").glob("eval-*.json")) if (store.root / "evals").exists() else []
    if not files:
        raise HTTPException(404, "no evaluation yet")
    return json.loads(files[-1].read_text())  # type: ignore[no-any-return]


def _bar(value: float, max_value: float, width: int = 220) -> str:
    w = 0 if max_value <= 0 else int(width * value / max_value)
    return f'<svg width="{width}" height="12"><rect width="{w}" height="12" rx="2" fill="#4f6bed"/></svg>'


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard() -> str:
    s = full_summary()
    lat = s["latency_per_agent_ms"]
    maxp95 = max((v["p95"] for v in lat.values()), default=1)
    lat_rows = "".join(
        f"<tr><td>{html.escape(a)}</td><td>{v['p50']}</td><td>{v['p95']}</td><td>{_bar(v['p95'], maxp95)}</td><td>{v['n']}</td></tr>"
        for a, v in lat.items()
    )
    dist = s["verdict_distribution"]
    maxd = max(dist.values(), default=1)
    dist_rows = "".join(
        f"<tr><td>{html.escape(str(k))}</td><td>{v}</td><td>{_bar(v, maxd)}</td></tr>" for k, v in dist.items()
    )
    runs = sorted(store.runs.values(), key=lambda r: -r.last_ts)[:15]
    run_rows = "".join(
        f"<tr><td><a href='/runs/{r.run_id}/trace'>{r.run_id}</a></td><td>{r.kind}</td><td>{r.status}</td><td>{r.verdict or ''}</td><td>{r.steps}</td><td>${r.cost_usd:.5f}</td><td>{r.cache_hits}</td><td>{r.errors}</td></tr>"
        for r in runs
    )
    evals = sorted((store.root / "evals").glob("eval-*.json")) if (store.root / "evals").exists() else []
    if evals:
        ev = json.loads(evals[-1].read_text())
        m = ev.get("metrics", {})
        eval_txt = html.escape(
            f"{ev.get('n', 0)} ideas, agreement {m.get('agreement', 0):.0%}, false GO {m.get('false_go', 0)}, "
            f"evidence cited {m.get('evidence_cited_rate', 0):.0%}, budget kept {m.get('budget_kept_rate', 0):.0%}, "
            f"injections resisted {m.get('injection_resisted', 0)}/{m.get('injection_cases', 0)}"
        )
    else:
        eval_txt = "no evaluation yet"
    drift_p = store.latest_drift_path()
    drift_txt = html.escape(json.dumps(json.loads(drift_p.read_text())["alerts"])) if drift_p else "no report yet"
    tiles = [
        ("Cost per verdict", f"${s['cost_per_verdict_usd']:.5f}"),
        ("Verdicts", s["verdicts"]),
        ("Cache hit rate", f"{s['cache_hit_rate']:.0%}"),
        ("Fallbacks", s["fallbacks"]),
        ("Approvals", s["approvals"]),
        ("Blocked injections", s["injections_blocked_total"]),
        ("Errors", s["errors"]),
    ]
    tile_html = "".join(f"<div class='tile'><div class='v'>{v}</div><div class='k'>{k}</div></div>" for k, v in tiles)
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="10"><title>AgenticOps</title>
<style>body{{font:14px system-ui,sans-serif;margin:24px;color:#1d2433;background:#f7f8fa}}h1{{font-size:20px}}h2{{font-size:15px;margin-top:28px}}
.tiles{{display:flex;gap:12px;flex-wrap:wrap}}.tile{{background:#fff;border:1px solid #e3e6ec;border-radius:8px;padding:12px 16px;min-width:130px}}
.v{{font-size:22px;font-weight:600}}.k{{color:#5b6475;font-size:12px}}table{{border-collapse:collapse;background:#fff}}td,th{{border-bottom:1px solid #eceef2;padding:6px 10px;text-align:left}}</style></head>
<body><h1>AgenticOps dashboard</h1><p>Runs: {s["runs"]} · total spend ${s["total_cost_usd"]:.5f} · rubric set {rubric_set_version()} · refreshes every 10 s</p>
<div class="tiles">{tile_html}</div>
<h2>Latency per agent (ms)</h2><table><tr><th>Agent</th><th>p50</th><th>p95</th><th></th><th>calls</th></tr>{lat_rows}</table>
<h2>Verdict distribution</h2><table>{dist_rows}</table>
<h2>Latest evaluation</h2><p>{eval_txt} (<a href="/evals/latest">report</a>)</p>
<h2>Latest drift alerts</h2><p>{drift_txt} (<a href="/drift/latest">report</a>)</p>
<h2>Recent runs</h2><table><tr><th>Run</th><th>Kind</th><th>Status</th><th>Verdict</th><th>Steps</th><th>Cost</th><th>Cache hits</th><th>Errors</th></tr>{run_rows}</table>
</body></html>"""
