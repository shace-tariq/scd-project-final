"""M10 scoring: fine-tuned model -> hosted model -> feature rules. Every output is schema-checked.

The model only gives a score with evidence; it never sees or returns a verdict.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from idea_common.feature_rules import rule_score
from idea_common.llm import ChatModel, LLMError, OpenAICompatible, Usage, chat_json, hosted_from_env
from idea_common.registry import prompt, rubrics
from idea_common.sanitize import fence, sanitize
from idea_common.schemas import Dimension, DimensionScore

log = logging.getLogger("scorer")


class EvidenceIn(BaseModel):
    evidence_id: str
    quote: str
    source: str = ""


class ScoreRequest(BaseModel):
    dimension: Dimension
    idea: str = Field(min_length=3, max_length=4000)
    profile: dict[str, Any] = Field(default_factory=dict)
    evidence: list[EvidenceIn] = Field(default_factory=list)
    features: dict[str, float] = Field(default_factory=dict)
    backend: str | None = None  # force: local | hosted | rules (used by the comparison script)


class ModelReply(BaseModel):
    score: float = Field(ge=0, le=5)
    confidence: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list)
    reason: str = ""
    abstain: bool = False


class ScoreResponse(BaseModel):
    score: DimensionScore
    backend: str
    fallbacks: list[str] = Field(default_factory=list)
    usage: dict[str, float] = Field(default_factory=dict)


def build_user_prompt(req: ScoreRequest) -> str:
    ev = "\n".join(f"[{e.evidence_id}] ({e.source}) {sanitize(e.quote).text[:400]}" for e in req.evidence[:12])
    feats = ", ".join(f"{k}={v:g}" for k, v in sorted(req.features.items()))
    prof = ", ".join(
        f"{k}={v}"
        for k, v in req.profile.items()
        if k in ("skills", "hours_per_week", "weeks_available", "team_size", "compute", "goal", "interests")
    )
    return f"IDEA: {sanitize(req.idea).text}\nPROFILE: {prof}\nFEATURES: {feats}\nEVIDENCE:\n{fence(ev)}"


def system_prompt(dim: Dimension) -> str:
    r = rubrics()[dim.value]
    return f"Score the idea on {dim.value} using rubric {r.ref}. Reply with JSON only.\n{prompt('scorer')}\n{r.prompt_block()}"


# ---------------------------------------------------------------- backends


@dataclass
class Scorer:
    local: ChatModel | None = None
    hosted: ChatModel | None = None
    stats: dict[str, int] = field(
        default_factory=lambda: {"local": 0, "hosted": 0, "rules": 0, "abstain": 0, "fallback": 0, "invalid": 0}
    )

    @classmethod
    def from_env(cls) -> Scorer:
        local = None
        if os.environ.get("MODEL_URL"):
            local = OpenAICompatible(
                base_url=os.environ["MODEL_URL"],
                model=os.environ.get("MODEL_NAME", "scorer-lora"),
                name=os.environ.get("MODEL_NAME", "scorer-lora@v1"),
                timeout_s=float(os.environ.get("MODEL_TIMEOUT_S", "60")),
            )
        return cls(local=local, hosted=hosted_from_env())

    def _model_score(self, model: ChatModel, req: ScoreRequest) -> tuple[ModelReply, Usage]:
        reply, usage = chat_json(
            model, system_prompt(req.dimension), build_user_prompt(req), ModelReply, max_tokens=300
        )
        allowed = {e.evidence_id for e in req.evidence}
        by_card: dict[str, str] = {}
        for e in req.evidence:  # models often cite the card id without its chunk suffix
            by_card.setdefault(e.evidence_id.split("#")[0], e.evidence_id)
        reply.evidence_ids = list(dict.fromkeys(e if e in allowed else by_card.get(e, e) for e in reply.evidence_ids))
        bad = [e for e in reply.evidence_ids if e not in allowed]
        if bad:
            self.stats["invalid"] += 1
            raise LLMError(f"cited unknown evidence ids {bad}")
        if not reply.abstain and not reply.evidence_ids:
            self.stats["invalid"] += 1
            raise LLMError("score without evidence ids")
        return reply, usage

    def score(self, req: ScoreRequest) -> ScoreResponse:
        r = rubrics()[req.dimension.value]
        if not req.evidence:
            self.stats["abstain"] += 1
            return ScoreResponse(
                score=DimensionScore(
                    dimension=req.dimension,
                    abstained=True,
                    reason="no evidence retrieved, scorer abstains",
                    rubric_version=r.ref,
                    features=req.features,
                ),
                backend="none",
            )
        chain: list[tuple[str, ChatModel | None]] = [("local", self.local), ("hosted", self.hosted)]
        if req.backend:
            chain = [(n, m) for n, m in chain if n == req.backend]
        fallbacks: list[str] = []
        if req.backend != "rules":
            for name, model in chain:
                if model is None:
                    continue
                try:
                    reply, usage = self._model_score(model, req)
                except LLMError as exc:
                    log.warning("scorer backend %s failed: %s", name, exc)
                    fallbacks.append(f"{name}: {exc}")
                    self.stats["fallback"] += 1
                    continue
                if reply.abstain:
                    # Evidence was retrieved (the empty case returned above), so a model abstain is not
                    # "no evidence": score from the evidence-derived features instead of dropping the dimension.
                    fallbacks.append(f"{name}: model abstained with {len(req.evidence)} evidence items")
                    self.stats["fallback"] += 1
                    break
                self.stats[name] += 1
                ds = DimensionScore(
                    dimension=req.dimension,
                    score=None if reply.abstain else reply.score,
                    confidence=reply.confidence,
                    evidence_ids=reply.evidence_ids,
                    features=req.features,
                    reason=reply.reason[:500],
                    rubric_version=r.ref,
                    model=model.name,
                    abstained=reply.abstain,
                )
                return ScoreResponse(
                    score=ds,
                    backend=name,
                    fallbacks=fallbacks,
                    usage={
                        "tokens_in": usage.tokens_in,
                        "tokens_out": usage.tokens_out,
                        "cost_usd": usage.cost_usd,
                        "latency_ms": usage.latency_ms,
                        "retries": usage.retries,
                    },
                )
        s, conf, why = rule_score(req.dimension, req.features)
        self.stats["rules"] += 1
        ids = [e.evidence_id for e in req.evidence[:3]]
        ds = DimensionScore(
            dimension=req.dimension,
            score=s,
            confidence=conf,
            evidence_ids=ids,
            features=req.features,
            reason=f"Computed from features: {why} [{', '.join(ids)}]",
            rubric_version=r.ref,
            model="rules@v1",
        )
        return ScoreResponse(score=ds, backend="rules", fallbacks=fallbacks)
