"""Load and validate the verdict rules (mounted from a ConfigMap in Kubernetes)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, model_validator

from idea_common.schemas import ALL_DIMENSIONS, Dimension, Goal


def _default_config_path() -> Path:
    """Repo checkout: <repo>/config/verdict.yaml. Container: /app/config/verdict.yaml."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "config" / "verdict.yaml"
        if candidate.exists():
            return candidate
    return Path("/app/config/verdict.yaml")


class Thresholds(BaseModel):
    T_go: float
    T_no: float
    floor: float

    @model_validator(mode="after")
    def _ordered(self) -> Thresholds:
        if not 0 <= self.T_no <= self.T_go <= 100:
            raise ValueError("thresholds must satisfy 0 <= T_no <= T_go <= 100")
        return self


class ConfidenceRules(BaseModel):
    min_confidence: float
    dimension_weight: float
    source_weight: float
    sources_for_full_credit: int


class EvidenceGate(BaseModel):
    min_sources: int
    min_platforms: int


class DuplicateGate(BaseModel):
    min_differentiation_to_override: float


class Gates(BaseModel):
    evidence: EvidenceGate
    duplicate: DuplicateGate


class ChallengeRules(BaseModel):
    score_penalty_per_objection: float
    max_score_penalty: float
    confidence_penalty_per_objection: float


class SensitivityRules(BaseModel):
    weight_shift: float
    score_shift: float


class WhatIfRules(BaseModel):
    step: float
    max_suggestions: int


class VerdictConfig(BaseModel):
    config_version: str
    engine_version: str
    thresholds: Thresholds
    confidence: ConfidenceRules
    gates: Gates
    challenge: ChallengeRules
    sensitivity: SensitivityRules
    whatif: WhatIfRules
    weights: dict[Goal, dict[Dimension, float]]

    @model_validator(mode="after")
    def _weights_complete(self) -> VerdictConfig:
        for goal in Goal:
            row = self.weights.get(goal)
            if row is None:
                raise ValueError(f"missing weights for goal {goal.value}")
            if set(row) != set(ALL_DIMENSIONS):
                raise ValueError(f"weights for {goal.value} must name all six dimensions")
            if abs(sum(row.values()) - 100) > 1e-6:
                raise ValueError(f"weights for {goal.value} must add to 100")
        return self


def load_config(path: str | Path | None = None) -> VerdictConfig:
    cfg_path = Path(path or os.environ.get("VERDICT_CONFIG") or _default_config_path())
    with cfg_path.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return VerdictConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_config() -> VerdictConfig:
    return load_config()
