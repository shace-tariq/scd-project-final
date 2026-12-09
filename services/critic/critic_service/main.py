"""M12 HTTP service: POST /check, /rail/input, /approval."""

from __future__ import annotations

import os
from typing import Any

from prometheus_client import Counter

from idea_common.llm import hosted_from_env
from idea_common.service import ServiceClient, create_app

from .core import (
    ApprovalDecision,
    ApprovalRequest,
    CheckRequest,
    ClaimResult,
    RailRequest,
    RailResult,
    approval_policy,
    check_claims,
    input_rail,
)

CLAIMS = Counter("critic_claims_total", "Claims checked", ["supported"])
RAIL = Counter("critic_input_blocked_total", "User inputs blocked by the input rail")

kb = ServiceClient(os.environ.get("KB_URL", "http://kb:8000"), timeout_s=20)
llm = hosted_from_env() if os.environ.get("CRITIC_USE_LLM", "0") == "1" else None
app = create_app("critic")


def lookup(ids: list[str]) -> dict[str, Any]:
    return kb.post("/evidence/batch", {"ids": ids})  # type: ignore[no-any-return]


@app.post("/check", response_model=list[ClaimResult])
def check(req: CheckRequest) -> list[ClaimResult]:
    res = check_claims(req, lookup, llm)
    for r in res:
        CLAIMS.labels(str(r.supported).lower()).inc()
    return res


@app.post("/rail/input", response_model=RailResult)
def rail(req: RailRequest) -> RailResult:
    res = input_rail(req)
    if not res.allowed:
        RAIL.inc()
    return res


@app.post("/approval", response_model=ApprovalDecision)
def approval(req: ApprovalRequest) -> ApprovalDecision:
    return approval_policy(req)
