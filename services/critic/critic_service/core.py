"""M12 Critic and Guardrails: claim checks against evidence, input rail, budget approval policy."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from idea_common.llm import ChatModel, LLMError, chat_json
from idea_common.registry import prompt
from idea_common.sanitize import fence, find_injections, sanitize

_WORD = re.compile(r"[a-z0-9]{3,}")
STOP = set(
    "the and for with that this from are was were have has had not but you your our their its into about than then them they there what when which who why how can will would could should does did".split()
)


class Claim(BaseModel):
    id: str = ""
    text: str = Field(min_length=1, max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list)


class CheckRequest(BaseModel):
    claims: list[Claim]
    min_overlap: float = 0.2


class ClaimResult(BaseModel):
    id: str
    supported: bool
    reason: str
    overlap: float = 0.0
    missing_ids: list[str] = Field(default_factory=list)
    method: str = "overlap"


def content_words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in STOP}


def overlap(claim: str, quotes: list[str]) -> float:
    cw = content_words(claim)
    if not cw:
        return 0.0
    qw: set[str] = set().union(*(content_words(q) for q in quotes)) if quotes else set()
    return len(cw & qw) / len(cw)


class Verdict(BaseModel):
    supported: bool
    reason: str = ""


def check_claims(
    req: CheckRequest, lookup: Callable[[list[str]], dict[str, Any]], llm: ChatModel | None = None
) -> list[ClaimResult]:
    ids = sorted({e for c in req.claims for e in c.evidence_ids})
    found = lookup(ids) if ids else {}
    out = []
    for c in req.claims:
        if not c.evidence_ids:
            out.append(ClaimResult(id=c.id, supported=False, reason="no evidence id given"))
            continue
        missing = [e for e in c.evidence_ids if not found.get(e)]
        quotes = [found[e]["quote"] for e in c.evidence_ids if found.get(e)]
        if not quotes:
            out.append(
                ClaimResult(
                    id=c.id, supported=False, reason="evidence ids not in the knowledge base", missing_ids=missing
                )
            )
            continue
        ov = overlap(c.text, quotes)
        supported = ov >= req.min_overlap
        method = "overlap"
        reason = f"{ov:.0%} of the claim's key words appear in the cited evidence"
        if llm is not None:
            try:
                v, _ = chat_json(
                    llm,
                    prompt("critic"),
                    f"CLAIM: {sanitize(c.text).text}\nEVIDENCE:\n{fence(chr(10).join(quotes))}",
                    Verdict,
                    max_tokens=120,
                )
                supported = v.supported and ov > 0.05
                reason = v.reason or reason
                method = "llm+overlap"
            except LLMError:
                pass
        out.append(
            ClaimResult(
                id=c.id, supported=supported, reason=reason, overlap=round(ov, 3), missing_ids=missing, method=method
            )
        )
    return out


# ---------------------------------------------------------------- input rail

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"\+?\d[\d\s().-]{8,}\d")


class RailRequest(BaseModel):
    text: str
    max_len: int = 4000


class RailResult(BaseModel):
    allowed: bool
    cleaned: str
    reasons: list[str] = Field(default_factory=list)
    flagged: list[str] = Field(default_factory=list)


def input_rail(req: RailRequest) -> RailResult:
    text = req.text or ""
    reasons: list[str] = []
    if len(text.strip()) < 3:
        return RailResult(allowed=False, cleaned="", reasons=["input too short"])
    if len(text) > req.max_len:
        reasons.append(f"input cut to {req.max_len} characters")
        text = text[: req.max_len]
    flagged = find_injections(text)
    if flagged:
        return RailResult(
            allowed=False,
            cleaned=sanitize(text).text,
            reasons=["input tries to instruct the system: " + ", ".join(sorted(set(flagged)))],
            flagged=flagged,
        )
    cleaned = EMAIL.sub("[email removed]", text)
    cleaned = PHONE.sub("[phone removed]", cleaned)
    if cleaned != text:
        reasons.append("personal contact details removed")
    return RailResult(allowed=True, cleaned=sanitize(cleaned).text, reasons=reasons)


# ---------------------------------------------------------------- approval above budget


class ApprovalRequest(BaseModel):
    action: str
    estimated_cost_usd: float = Field(ge=0)
    spent_usd: float = Field(ge=0)
    budget_usd: float = Field(gt=0)


class ApprovalDecision(BaseModel):
    needs_approval: bool
    message: str


def approval_policy(req: ApprovalRequest) -> ApprovalDecision:
    total = req.spent_usd + req.estimated_cost_usd
    if total > req.budget_usd:
        return ApprovalDecision(
            needs_approval=True,
            message=f"{req.action} costs about ${req.estimated_cost_usd:.4f}; total ${total:.4f} would exceed the ${req.budget_usd:.4f} budget. Approve to continue.",
        )
    return ApprovalDecision(needs_approval=False, message="within budget")
