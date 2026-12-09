"""Model server wrapper: schema validation, retry once, then 502 so the scorer falls back."""

from __future__ import annotations

import json

import httpx
import respx
from fastapi.testclient import TestClient

from model_api.main import app, parse_reply

REQ = {"dimension": "demand_pain", "idea": "A tool for students", "evidence": [{"evidence_id": "c#c0", "quote": "q"}]}
GOOD = json.dumps({"score": 3.5, "confidence": 0.7, "evidence_ids": ["c#c0"], "reason": "r [c#c0]"})


def _resp(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 5}})


def test_parse_reply_rejects_unknown_ids() -> None:
    assert parse_reply("```json\n" + GOOD + "\n```", {"c#c0"}).score == 3.5
    for bad in ("nope", json.dumps({"score": 9, "confidence": 1}), GOOD.replace("c#c0", "x#c9")):
        try:
            parse_reply(bad, {"c#c0"})
        except Exception:
            continue
        raise AssertionError(bad)


@respx.mock
def test_score_retries_once_then_succeeds() -> None:
    route = respx.post("http://localhost:8080/v1/chat/completions").mock(side_effect=[_resp("garbage"), _resp(GOOD)])
    r = TestClient(app).post("/score", json=REQ)
    assert r.status_code == 200 and r.json()["attempts"] == 2 and route.call_count == 2


@respx.mock
def test_score_gives_502_after_two_invalid_replies() -> None:
    respx.post("http://localhost:8080/v1/chat/completions").mock(return_value=_resp("{}"))
    assert TestClient(app).post("/score", json=REQ).status_code == 502


@respx.mock
def test_ready_follows_llama() -> None:
    respx.get("http://localhost:8080/health").mock(return_value=httpx.Response(503))
    assert TestClient(app).get("/ready").status_code == 503
