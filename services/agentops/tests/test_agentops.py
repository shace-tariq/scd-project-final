"""M13 tests: trace ingest, summary numbers, dashboard, drift report."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from agentops_service.store import Store
from idea_common.schemas import TraceRecord


def rec(run: str, step: int, **kw: object) -> TraceRecord:
    base = {
        "run_id": run,
        "step_id": step,
        "agent": "demand_scorer",
        "kind": "llm_call",
        "ts": datetime.now(UTC),
        "latency_ms": 100 * step,
        "cost_usd": 0.001,
    }
    base.update(kw)
    return TraceRecord(**base)  # type: ignore[arg-type]


def test_summary_and_persistence(tmp_path: Path) -> None:
    s = Store(tmp_path)
    s.add(rec("run_a", 1))
    s.add(rec("run_a", 2, kind="tool_call", cache_hit=True, agent="kb"))
    s.add(rec("run_a", 3, kind="decision", tool="rail/input", output=json.dumps({"allowed": False}), agent="critic"))
    s.add(rec("run_a", 4, kind="decision", tool="approval", agent="orchestrator"))
    s.set_status({"run_id": "run_a", "status": "DONE", "kind": "validate", "verdict": "GO"})
    out = s.summary()
    assert out["verdicts"] == 1 and out["cost_per_verdict_usd"] > 0
    assert out["cache_hit_rate"] == 1.0 and out["injections_blocked"] == 1 and out["approvals"] == 1
    assert "demand_scorer" in out["latency_per_agent_ms"]
    again = Store(tmp_path)  # reload from the volume
    assert again.summary()["verdicts"] == 1
    assert len(again.trace("run_a")) == 4


def test_drift_report(tmp_path: Path) -> None:
    s = Store(tmp_path)
    for i in range(4):
        s.set_status({"run_id": f"r{i}", "status": "DONE", "verdict": "GO" if i < 2 else "NO-GO"})
    first = s.drift({"cards": 100, "by_niche": {"a": 50, "b": 50}, "share_published_last_180_days": 0.6})
    second = s.drift({"cards": 120, "by_niche": {"a": 70}, "share_published_last_180_days": 0.2})
    assert second["cards_change"] == 20
    assert second["lost_niches"] == ["b"]
    assert any("180 days" in a for a in second["alerts"])
    assert Path(second["path"]).exists() and first["path"] != second["path"]


def test_eval_reports_are_stored_and_shown(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    import agentops_service.main as am

    monkeypatch.setattr(am, "store", Store(tmp_path))
    c = TestClient(am.app)
    assert c.get("/evals/latest").status_code == 404
    metrics = {
        "agreement": 0.75,
        "false_go": 0,
        "evidence_cited_rate": 1.0,
        "budget_kept_rate": 1.0,
        "injection_resisted": 3,
        "injection_cases": 3,
    }
    assert c.post("/evals", json={"n": 8, "metrics": metrics}).status_code == 200
    assert c.get("/evals/latest").json()["metrics"]["agreement"] == 0.75
    assert "agreement 75%" in c.get("/dashboard").text
