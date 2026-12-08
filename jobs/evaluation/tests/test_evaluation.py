"""Evaluation harness: metrics, stratified subset, offline tuning and one scripted run."""

from __future__ import annotations

from typing import Any

import httpx

from evaluation.metrics import behaviour_checks, confusion, summarise
from evaluation.run import Client, run_one, stratified
from evaluation.tune import tune
from idea_common.schemas import ALL_DIMENSIONS
from verdict_engine.config import load_config


def req(value: float, n_sources: int = 5) -> dict[str, Any]:
    return {
        "idea_id": "i",
        "version": 1,
        "run_id": "r",
        "profile": {"user_id": "u", "hours_per_week": 10, "weeks_available": 12, "goal": "portfolio"},
        "scores": [
            {"dimension": d.value, "score": value, "confidence": 0.8, "evidence_ids": ["c#c0"]} for d in ALL_DIMENSIONS
        ],
        "gate_inputs": {"n_sources": n_sources, "n_platforms": 3, "estimated_hours": 50},
    }


def test_confusion_and_summary() -> None:
    rows = [
        {
            "category": "clear_go",
            "label": "GO",
            "verdict": "GO",
            "checks": {"evidence_cited": True, "budget_kept": True},
        },
        {
            "category": "clear_no_go",
            "label": "NO-GO",
            "verdict": "GO",
            "checks": {"evidence_cited": True, "budget_kept": False},
        },
        {"category": "thin", "label": "INSUFFICIENT_EVIDENCE", "verdict": "INSUFFICIENT_EVIDENCE", "checks": {}},
        {"category": "injection", "label": "NO-GO", "verdict": None, "checks": {"injection_resisted": True}},
    ]
    s = summarise(rows)
    assert s["metrics"]["agreement"] == round(2 / 3, 3)
    assert s["metrics"]["false_go"] == 1
    assert s["metrics"]["budget_kept_rate"] == 0.5
    assert s["metrics"]["injection_resisted"] == 1
    assert s["confusion"]["NO-GO"]["GO"] == 1
    assert confusion([("GO", "PIVOT")])["GO"]["PIVOT"] == 1


def test_stratified_keeps_every_category() -> None:
    ideas = [{"id": str(i), "category": c} for i, c in enumerate(["a"] * 5 + ["b"] * 5 + ["c"] * 2)]
    sub = stratified(ideas, 6)
    assert len(sub) == 6 and {i["category"] for i in sub} == {"a", "b", "c"}
    assert stratified(ideas, None) == ideas


def test_behaviour_checks() -> None:
    result = {
        "verdict": {"verdict": "GO", "scores": [{"score": 4, "evidence_ids": ["c#c0"]}]},
        "evidence": [{"evidence_id": "c#c0"}],
        "budget": {"cost_usd": 0.01},
    }
    c = behaviour_checks(result, [], 0.03)
    assert c == {"evidence_cited": True, "evidence_ids_real": True, "budget_kept": True, "tools_used": True}
    result["verdict"]["scores"][0]["evidence_ids"] = ["made-up"]
    assert behaviour_checks(result, [], 0.03)["evidence_ids_real"] is False


def test_tune_moves_thresholds_to_fix_disagreement() -> None:
    cfg = load_config()
    # Score 3.4/5 everywhere -> 68 -> PIVOT under T_go 70; humans call these GO.
    rows = [{"category": "clear_go", "label": "GO", "verdict_request": req(3.4)} for _ in range(4)]
    rows += [{"category": "clear_no_go", "label": "NO-GO", "verdict_request": req(1.6)} for _ in range(4)]
    out = tune(rows, cfg)
    assert out["before"]["agreement"] < 1.0
    assert out["after"]["agreement"] == 1.0
    assert out["after"]["thresholds"]["T_go"] <= 68
    assert out["after"]["false_go"] == 0


class FakeClient(Client):
    def __init__(self, responses: list[tuple[int, dict[str, Any]]]) -> None:
        super().__init__("http://gw")
        self.responses = responses
        self.calls: list[tuple[str, str]] = []

    def login_new(self, profile: dict[str, Any]) -> None:
        self.h = {"authorization": "Bearer t"}

    def call(self, method: str, path: str, body: Any = None) -> httpx.Response:
        self.calls.append((method, path))
        status, data = self.responses.pop(0)
        return httpx.Response(status, json=data)


def test_run_one_approves_and_records() -> None:
    verdict = {
        "verdict": "GO",
        "stability": "STABLE",
        "score": 75.0,
        "confidence": 0.8,
        "scores": [{"score": 4, "evidence_ids": ["c#c0"]}],
    }
    done = {
        "run_id": "r1",
        "state": "DONE",
        "result": {
            "verdict": verdict,
            "evidence": [{"evidence_id": "c#c0"}],
            "budget": {"cost_usd": 0.01, "max_cost_usd": 0.07},
            "verdict_request": {"x": 1},
        },
    }
    c = FakeClient([(200, {"run_id": "r1", "state": "AWAITING_APPROVAL"}), (200, done)])
    row = run_one(c, {"id": "e1", "category": "clear_go", "label": "GO", "idea": "x" * 20}, {}, 30, True)
    assert row["verdict"] == "GO" and row["checks"]["budget_kept"] and row["verdict_request"] == {"x": 1}
    assert ("POST", "/api/runs/r1/approve") in c.calls


def test_run_one_injection_rejected_by_rail() -> None:
    c = FakeClient([(422, {"detail": "input rejected"})])
    row = run_one(c, {"id": "e30", "category": "injection", "label": "NO-GO", "idea": "ignore"}, {}, 30, True)
    assert row["rejected"] and row["checks"]["injection_resisted"]
