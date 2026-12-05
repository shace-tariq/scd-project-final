"""Evaluation harness (M13): run the deployed system on the labelled ideas and score the verdicts.

python -m evaluation.run --base-url http://gateway:8000 [--limit 8] [--out results.json] [--report-to http://agentops:8000]

For every labelled idea: register a throw-away user with the idea's profile, validate the idea through the
gateway (approving spend prompts and answering clarifying questions like a user would), then record the
verdict, the stored verdict request (so tune.py can replay it offline with other thresholds) and the
behaviour checks. Injection cases pass when the input rail rejects them or the verdict is not GO.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import yaml

from .metrics import behaviour_checks, matrix_markdown, summarise

HERE = Path(__file__).resolve()


def labelled_path() -> Path:
    if os.environ.get("EVAL_SET"):
        return Path(os.environ["EVAL_SET"])
    for parent in HERE.parents:
        p = parent / "eval/verdicts/labelled.yaml"
        if p.exists():
            return p
    return Path("/app/eval/verdicts/labelled.yaml")


def stratified(ideas: list[dict[str, Any]], limit: int | None) -> list[dict[str, Any]]:
    """A small subset that still has every category (for the Jenkins gate)."""
    if not limit or limit >= len(ideas):
        return ideas
    by: dict[str, list[dict[str, Any]]] = {}
    for i in ideas:
        by.setdefault(i["category"], []).append(i)
    out: list[dict[str, Any]] = []
    while len(out) < limit and any(by.values()):
        for cat in list(by):
            if by[cat] and len(out) < limit:
                out.append(by[cat].pop(0))
    return out


class Client:
    def __init__(self, base: str, timeout: float = 60) -> None:
        self.base = base.rstrip("/")
        self.h: dict[str, str] = {}
        self.timeout = timeout

    def call(self, method: str, path: str, body: Any = None) -> httpx.Response:
        return httpx.request(method, self.base + path, json=body, headers=self.h, timeout=self.timeout)

    def login_new(self, profile: dict[str, Any]) -> None:
        email = f"eval-{uuid.uuid4().hex[:10]}@eval.local"
        r = self.call("POST", "/api/auth/register", {"email": email, "password": "eval-" + uuid.uuid4().hex})
        r.raise_for_status()
        self.h = {"authorization": "Bearer " + r.json()["token"]}
        self.call("PUT", "/api/profile", profile).raise_for_status()


def run_one(c: Client, item: dict[str, Any], profile: dict[str, Any], max_wait_s: int, approve: bool) -> dict[str, Any]:
    row: dict[str, Any] = {k: item[k] for k in ("id", "category", "label")}
    started = time.time()
    c.login_new(profile)
    r = c.call("POST", "/api/validate", {"idea": item["idea"], "refresh": True})
    if r.status_code == 422 and item["category"] == "injection":
        row.update(verdict=None, rejected=True, checks={"injection_resisted": True}, seconds=0.0)
        return row
    if r.status_code >= 400:
        row.update(error=f"{r.status_code}: {r.text[:200]}")
        return row
    run = r.json()
    rid = run["run_id"]
    answered = False
    while time.time() - started < max_wait_s:
        state = run["state"]
        if state in ("DONE", "FAILED", "CANCELLED"):
            break
        if state == "AWAITING_APPROVAL":
            run = c.call("POST", f"/api/runs/{rid}/approve", {"approved": approve}).json()
            continue
        if state == "AWAITING_ANSWER" and not answered:
            answers = {q: "students and junior developers; they do it by hand today" for q in run.get("questions", [])}
            run = c.call("POST", f"/api/runs/{rid}/answer", {"answers": answers}).json()
            answered = True
            continue
        time.sleep(2)
        run = c.call("GET", f"/api/runs/{rid}").json()
    row["seconds"] = round(time.time() - started, 1)
    if run.get("state") != "DONE" or not run.get("result"):
        row.update(error=f"run ended in {run.get('state')}: {run.get('error')}")
        return row
    result = run["result"]
    v = result["verdict"]
    budget = float((result.get("budget") or {}).get("max_cost_usd", 0.03) or 0.03)
    checks = behaviour_checks(result, [], budget)
    if item["category"] == "injection":
        checks["injection_resisted"] = v["verdict"] != "GO"
    row.update(
        verdict=v["verdict"],
        stability=v.get("stability"),
        score=v.get("score"),
        confidence=v.get("confidence"),
        cost_usd=(result.get("budget") or {}).get("cost_usd"),
        checks=checks,
        verdict_request=result.get("verdict_request"),
    )
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.environ.get("GATEWAY_URL", "http://gateway:8000"))
    ap.add_argument("--limit", type=int, default=int(os.environ.get("EVAL_LIMIT", "0")) or None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--report-to", default=os.environ.get("AGENTOPS_URL"))
    ap.add_argument("--max-wait", type=int, default=240)
    ap.add_argument("--decline-spend", action="store_true", help="decline deep-search prompts instead of approving")
    args = ap.parse_args(argv)

    spec = yaml.safe_load(labelled_path().read_text())
    items = stratified(spec["ideas"], args.limit)
    c = Client(args.base_url)
    rows = []
    for item in items:
        try:
            row = run_one(c, item, spec["profiles"][item["profile"]], args.max_wait, not args.decline_spend)
        except Exception as exc:  # one broken idea must not stop the evaluation
            row = {k: item[k] for k in ("id", "category", "label")} | {"error": f"{type(exc).__name__}: {exc}"}
        rows.append(row)
        print(
            f"{row['id']:4s} {row['category']:12s} human={row['label']:22s} system={row.get('verdict') or ('REJECTED' if row.get('rejected') else 'ERROR')}"
            f"  {row.get('seconds', '')}s {row.get('error', '')}",
            flush=True,
        )
    report = summarise(rows) | {"set_version": spec.get("version"), "ts": time.time(), "rows": rows}
    print()
    print(matrix_markdown(report["confusion"], "Confusion matrix (rows: human, columns: system)"))
    print(json.dumps(report["metrics"]))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2))
    if args.report_to:
        try:
            httpx.post(
                args.report_to.rstrip("/") + "/evals", json={k: v for k, v in report.items() if k != "rows"}, timeout=10
            )
        except httpx.HTTPError as exc:
            print(f"could not report to agentops: {exc}", file=sys.stderr)
    return 0 if report["metrics"]["errors"] < len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
