"""Shared data formats (Guide Section 2). Every service validates its inputs and outputs with these."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class Dimension(StrEnum):
    DEMAND_PAIN = "demand_pain"
    COMPETITION = "competition"
    DIFFERENTIATION = "differentiation"
    FEASIBILITY = "feasibility"
    RISK = "risk"
    LEARNING = "learning"


ALL_DIMENSIONS: tuple[Dimension, ...] = tuple(Dimension)
# The floor applies to the first five dimensions only (Description 5.3).
FLOOR_DIMENSIONS: tuple[Dimension, ...] = ALL_DIMENSIONS[:5]


class Goal(StrEnum):
    STARTUP = "startup"
    PORTFOLIO = "portfolio"
    COURSE_PROJECT = "course_project"


class VerdictLabel(StrEnum):
    GO = "GO"
    PIVOT = "PIVOT"
    NO_GO = "NO-GO"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class Stability(StrEnum):
    STABLE = "STABLE"
    BORDERLINE = "BORDERLINE"


GateStatus = Literal["pass", "fail", "not_checked"]


# ---------------------------------------------------------------- idea card / profile (2.1)


class IdeaCard(BaseModel):
    id: str
    name: str
    summary: str
    problem: str = ""
    customer: str = ""
    niche_tags: list[str] = Field(default_factory=list)
    stage: str = "unknown"
    funding_usd: int | None = None
    source: str
    url: str
    published_at: date | None = None
    fetched_at: date
    text: str
    kind: Literal["product", "repo", "complaint", "article"] = "product"
    score: int = 0  # upvotes / stars / reactions on the source platform


class StudentProfile(BaseModel):
    user_id: str
    skills: list[str] = Field(default_factory=list)
    hours_per_week: float = Field(ge=0)
    weeks_available: float = Field(ge=0)
    team_size: int = Field(ge=1, default=1)
    compute: Literal["laptop", "free_gpu", "paid"] = "laptop"
    goal: Goal = Goal.PORTFOLIO
    interests: list[str] = Field(default_factory=list)
    version: int = 1

    @property
    def available_hours(self) -> float:
        return self.hours_per_week * self.weeks_available * self.team_size


# ---------------------------------------------------------------- evidence / dimension score (2.2)


class EvidenceItem(BaseModel):
    evidence_id: str
    card_id: str
    quote: str
    source: str
    url: str
    retrieved_at: datetime | None = None


class DimensionScore(BaseModel):
    dimension: Dimension
    score: float | None = Field(default=None, ge=0, le=5)
    confidence: float = Field(default=0.0, ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list)
    features: dict[str, float] = Field(default_factory=dict)
    reason: str = ""
    rubric_version: str = ""
    model: str = ""
    abstained: bool = False

    @property
    def usable(self) -> bool:
        """A score counts only if it exists, was not an abstention and cites evidence."""
        return not self.abstained and self.score is not None and len(self.evidence_ids) > 0


# ---------------------------------------------------------------- verdict / trace (2.3)


class WhatIfChange(BaseModel):
    change: str
    dimension: Dimension | None = None
    from_value: float | None = None
    to_value: float | None = None
    new_score: float | None = None
    new_verdict: VerdictLabel
    new_stability: Stability | None = None


class SensitivityFlip(BaseModel):
    perturbation: str
    score: float
    verdict: VerdictLabel


class SensitivityReport(BaseModel):
    runs: int
    flipped: int
    flips: list[SensitivityFlip] = Field(default_factory=list)


class Verdict(BaseModel):
    idea_id: str
    version: int
    run_id: str
    verdict: VerdictLabel
    stability: Stability
    score: float | None
    confidence: float
    gates: dict[str, GateStatus]
    gate_messages: dict[str, str] = Field(default_factory=dict)
    weights: dict[str, float]
    thresholds: dict[str, float]
    scores: list[DimensionScore]
    weakest_dimension: Dimension | None = None
    reasons: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    what_would_make_go: list[WhatIfChange] = Field(default_factory=list)
    sensitivity: SensitivityReport
    versions: dict[str, str]


class TraceRecord(BaseModel):
    run_id: str
    step_id: int
    parent_step: int | None = None
    agent: str
    kind: Literal["tool_call", "llm_call", "decision"]
    tool: str | None = None
    input: str = ""
    output: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    retries: int = 0
    model: str | None = None
    cache_hit: bool = False
    error: str | None = None
    ts: datetime
