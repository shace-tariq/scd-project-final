"""Component tests for the M11 HTTP API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from verdict_engine.main import app

client = TestClient(app)

REQUEST = {
    "idea_id": "idea_5",
    "run_id": "run_90",
    "profile": {"user_id": "u_12", "hours_per_week": 10, "weeks_available": 12, "team_size": 2, "goal": "portfolio"},
    "scores": [
        {"dimension": d, "score": s, "confidence": 0.8, "evidence_ids": [f"card_{d}#c0"]}
        for d, s in [
            ("demand_pain", 3.5),
            ("competition", 2.0),
            ("differentiation", 3.0),
            ("feasibility", 4.0),
            ("risk", 3.5),
            ("learning", 4.5),
        ]
    ],
    "gate_inputs": {"n_sources": 5, "n_platforms": 3, "estimated_hours": 120},
}


def test_health_and_ready() -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").status_code == 200


def test_verdict_endpoint() -> None:
    r = client.post("/verdict", json=REQUEST)
    assert r.status_code == 200
    body = r.json()
    assert body["score"] == 70.5
    assert body["verdict"] == "GO"
    assert body["versions"]["engine"] == "m11@v1"


def test_whatif_endpoint_creates_next_version() -> None:
    r = client.post("/whatif", json={"base": REQUEST, "score_changes": {"competition": 3.0}})
    assert r.status_code == 200
    assert r.json()["version"] == 2


def test_invalid_input_rejected() -> None:
    bad = dict(REQUEST, scores=[{"dimension": "demand_pain", "score": 9}])
    assert client.post("/verdict", json=bad).status_code == 422


def test_metrics_exposed() -> None:
    client.post("/verdict", json=REQUEST)
    assert "verdicts_total" in client.get("/metrics").text
