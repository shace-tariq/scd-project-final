"""M11 Verdict Engine.

Plain, deterministic code: no model, no randomness, no clock. The same request and
config always give the same verdict (Description Section 5, Figure 4).

Order of evaluation
    1. Apply accepted Challenge objections to the scores.
    2. Hard gates: evidence -> feasibility -> risk -> duplicate. A failed gate decides.
    3. Weighted score 0-100 and overall confidence. Low confidence -> INSUFFICIENT_EVIDENCE.
    4. GO / PIVOT / NO-GO from T_go, T_no and the floor.
    5. Sensitivity: every weight +/- 20 percent and the least confident score +/- 1.
    6. What would make this GO: smallest change that reaches a GO.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from idea_common.schemas import (
    ALL_DIMENSIONS,
    FLOOR_DIMENSIONS,
    Dimension,
    DimensionScore,
    GateStatus,
    SensitivityFlip,
    SensitivityReport,
    Stability,
    StudentProfile,
    Verdict,
    VerdictLabel,
    WhatIfChange,
)

from .config import VerdictConfig

GATE_ORDER = ("evidence", "feasibility", "risk", "duplicate")


# ---------------------------------------------------------------- request models


class GateInputs(BaseModel):
    """Facts the gates need. Computed upstream from the knowledge base (M6/M7) and scorers."""

    n_sources: int = Field(ge=0)
    n_platforms: int = Field(ge=0)
    estimated_hours: float = Field(ge=0)
    risk_blockers: list[str] = Field(default_factory=list)
    duplicate_product: str | None = None


class VerdictRequest(BaseModel):
    idea_id: str
    version: int = 1
    run_id: str
    profile: StudentProfile
    scores: list[DimensionScore]
    gate_inputs: GateInputs
    weights: dict[Dimension, float] | None = None
    accepted_objections: dict[Dimension, int] = Field(default_factory=dict)
    rubric_version: str = "r1"


class WhatIfRequest(BaseModel):
    """Apply concrete changes to a stored request and compute the next version."""

    base: VerdictRequest
    score_changes: dict[Dimension, float] = Field(default_factory=dict)
    estimated_hours: float | None = Field(default=None, ge=0)
    remove_risk_blockers: bool = False
    clear_duplicate: bool = False


# ---------------------------------------------------------------- internal state


@dataclass(frozen=True)
class _State:
    scores: dict[Dimension, float | None]
    confidences: dict[Dimension, float]
    weights: dict[Dimension, float]
    gate_inputs: GateInputs
    available_hours: float


@dataclass
class _Decision:
    label: VerdictLabel
    score: float | None
    confidence: float
    gates: dict[str, GateStatus]
    gate_messages: dict[str, str] = field(default_factory=dict)
    weakest: Dimension | None = None
    reasons: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    reached_scoring: bool = False


# ---------------------------------------------------------------- core maths


def weighted_score(scores: dict[Dimension, float | None], weights: dict[Dimension, float]) -> float:
    """Sum of weight x score, scaled to 0-100 (weights add to 100, scores are 0-5)."""
    total = sum(weights[d] * (scores[d] or 0.0) for d in ALL_DIMENSIONS)
    return total / 5.0


def overall_confidence(confidences: dict[Dimension, float], n_sources: int, cfg: VerdictConfig) -> float:
    rules = cfg.confidence
    mean_conf = sum(confidences[d] for d in ALL_DIMENSIONS) / len(ALL_DIMENSIONS)
    source_part = min(1.0, n_sources / rules.sources_for_full_credit)
    return rules.dimension_weight * mean_conf + rules.source_weight * source_part


def shift_weight(weights: dict[Dimension, float], target: Dimension, factor: float) -> dict[Dimension, float]:
    """Multiply one weight by `factor` and share the difference over the others in proportion."""
    new_target = weights[target] * factor
    delta = new_target - weights[target]
    others = [d for d in ALL_DIMENSIONS if d != target]
    others_total = sum(weights[d] for d in others)
    if others_total == 0:
        return dict(weights)
    shifted = {d: weights[d] - delta * weights[d] / others_total for d in others}
    shifted[target] = new_target
    return shifted


def weakest_dimension(scores: dict[Dimension, float | None], weights: dict[Dimension, float]) -> Dimension:
    """Lowest score; ties go to the dimension with the larger weight (it costs more)."""
    return min(ALL_DIMENSIONS, key=lambda d: (scores[d] if scores[d] is not None else -1.0, -weights[d]))


# ---------------------------------------------------------------- decision (Figure 4)


def _decide(state: _State, cfg: VerdictConfig) -> _Decision:
    gates: dict[str, GateStatus] = {g: "not_checked" for g in GATE_ORDER}
    gi = state.gate_inputs
    conf = overall_confidence(state.confidences, gi.n_sources, cfg)

    # Evidence gate: enough independent sources, and every dimension actually scored with evidence.
    ev = cfg.gates.evidence
    missing: list[str] = []
    if gi.n_sources < ev.min_sources:
        missing.append(f"need {ev.min_sources} independent sources, found {gi.n_sources}")
    if gi.n_platforms < ev.min_platforms:
        missing.append(f"need {ev.min_platforms} platforms, found {gi.n_platforms}")
    abstained = [d.value for d in ALL_DIMENSIONS if state.scores[d] is None]
    if abstained:
        missing.append("no evidence-backed score for: " + ", ".join(abstained))
    if missing:
        gates["evidence"] = "fail"
        return _Decision(
            label=VerdictLabel.INSUFFICIENT_EVIDENCE,
            score=None,
            confidence=conf,
            gates=gates,
            gate_messages={"evidence": "; ".join(missing)},
            reasons=["Evidence gate failed: the engine does not guess."],
            missing=missing,
        )
    gates["evidence"] = "pass"

    # Feasibility gate: estimated build effort fits the student's hours.
    if gi.estimated_hours > state.available_hours:
        gap = gi.estimated_hours - state.available_hours
        gates["feasibility"] = "fail"
        msg = f"estimated {gi.estimated_hours:g} h but only {state.available_hours:g} h available (short by {gap:g} h)"
        return _Decision(
            label=VerdictLabel.NO_GO,
            score=None,
            confidence=conf,
            gates=gates,
            gate_messages={"feasibility": msg},
            reasons=[f"Feasibility gate failed: {msg}."],
        )
    gates["feasibility"] = "pass"

    # Risk gate: no legal or safety blocker.
    if gi.risk_blockers:
        gates["risk"] = "fail"
        msg = "; ".join(gi.risk_blockers)
        return _Decision(
            label=VerdictLabel.NO_GO,
            score=None,
            confidence=conf,
            gates=gates,
            gate_messages={"risk": msg},
            reasons=[f"Risk gate failed: {msg}."],
        )
    gates["risk"] = "pass"

    # Duplicate gate: an existing same-user clone blocks unless differentiation is high enough.
    diff = state.scores[Dimension.DIFFERENTIATION] or 0.0
    override = cfg.gates.duplicate.min_differentiation_to_override
    if gi.duplicate_product and diff < override:
        gates["duplicate"] = "fail"
        msg = f"'{gi.duplicate_product}' already has the same core features for the same user"
        return _Decision(
            label=VerdictLabel.NO_GO,
            score=None,
            confidence=conf,
            gates=gates,
            gate_messages={"duplicate": msg},
            reasons=[f"Duplicate gate failed: {msg} (differentiation {diff:g} < {override:g})."],
        )
    gates["duplicate"] = "pass"

    # Weighted score and confidence.
    score = weighted_score(state.scores, state.weights)
    weakest = weakest_dimension(state.scores, state.weights)
    if conf < cfg.confidence.min_confidence:
        return _Decision(
            label=VerdictLabel.INSUFFICIENT_EVIDENCE,
            score=score,
            confidence=conf,
            gates=gates,
            weakest=weakest,
            reasons=[f"Confidence {conf:.2f} is below {cfg.confidence.min_confidence:g}: abstaining."],
            missing=[f"overall confidence {conf:.2f} < {cfg.confidence.min_confidence:g}"],
            reached_scoring=False,
        )

    th = cfg.thresholds
    floor_breaches = [d for d in FLOOR_DIMENSIONS if (state.scores[d] or 0.0) < th.floor]
    if score >= th.T_go and not floor_breaches:
        label = VerdictLabel.GO
        reasons = [f"Score {score:.1f} >= T_go {th.T_go:g} and no dimension below the floor."]
    elif score >= th.T_no:
        label = VerdictLabel.PIVOT
        if floor_breaches:
            names = ", ".join(d.value for d in floor_breaches)
            reasons = [f"Floor breached ({names} < {th.floor:g}); weakest dimension: {weakest.value}."]
        else:
            reasons = [f"Score {score:.1f} between T_no {th.T_no:g} and T_go {th.T_go:g}; weakest: {weakest.value}."]
    else:
        label = VerdictLabel.NO_GO
        reasons = [f"Score {score:.1f} is below T_no {th.T_no:g}."]

    return _Decision(
        label=label,
        score=score,
        confidence=conf,
        gates=gates,
        weakest=weakest,
        reasons=reasons,
        reached_scoring=True,
    )


# ---------------------------------------------------------------- sensitivity


def _least_confident(state: _State) -> Dimension:
    return min(ALL_DIMENSIONS, key=lambda d: (state.confidences[d], ALL_DIMENSIONS.index(d)))


def _perturbations(state: _State, cfg: VerdictConfig) -> list[tuple[str, _State]]:
    out: list[tuple[str, _State]] = []
    shift = cfg.sensitivity.weight_shift
    for dim in ALL_DIMENSIONS:
        for sign, factor in (("+", 1 + shift), ("-", 1 - shift)):
            w = shift_weight(state.weights, dim, factor)
            desc = f"weight {dim.value} {sign}{shift * 100:g}% ({state.weights[dim]:g} -> {w[dim]:g})"
            out.append((desc, _State(state.scores, state.confidences, w, state.gate_inputs, state.available_hours)))
    lc = _least_confident(state)
    base = state.scores[lc] or 0.0
    for direction in (+1, -1):
        new = min(5.0, max(0.0, base + direction * cfg.sensitivity.score_shift))
        scores = dict(state.scores)
        scores[lc] = new
        desc = f"score {lc.value} {'+' if direction > 0 else '-'}{cfg.sensitivity.score_shift:g} ({base:g} -> {new:g})"
        out.append((desc, _State(scores, state.confidences, state.weights, state.gate_inputs, state.available_hours)))
    return out


def _sensitivity(state: _State, base: _Decision, cfg: VerdictConfig) -> SensitivityReport:
    if not base.reached_scoring:
        return SensitivityReport(runs=0, flipped=0)
    flips: list[SensitivityFlip] = []
    runs = _perturbations(state, cfg)
    for desc, perturbed in runs:
        d = _decide(perturbed, cfg)
        if d.label != base.label:
            flips.append(SensitivityFlip(perturbation=desc, score=round(d.score or 0.0, 2), verdict=d.label))
    return SensitivityReport(runs=len(runs), flipped=len(flips), flips=flips)


def _stability(report: SensitivityReport) -> Stability:
    return Stability.BORDERLINE if report.flipped > 0 else Stability.STABLE


# ---------------------------------------------------------------- what would make this GO


def _with_scores(state: _State, changes: dict[Dimension, float]) -> _State:
    scores = dict(state.scores)
    scores.update(changes)
    return _State(scores, state.confidences, state.weights, state.gate_inputs, state.available_hours)


def _gate_fixes(state: _State, decision: _Decision, cfg: VerdictConfig) -> tuple[_State, list[str]]:
    """Return a state where the failed gate is fixed, plus a description of the change."""
    gi = state.gate_inputs
    if decision.gates["feasibility"] == "fail":
        new_gi = gi.model_copy(update={"estimated_hours": state.available_hours})
        text = f"Cut scope from {gi.estimated_hours:g} h to {state.available_hours:g} h"
        return _State(state.scores, state.confidences, state.weights, new_gi, state.available_hours), [text]
    if decision.gates["risk"] == "fail":
        new_gi = gi.model_copy(update={"risk_blockers": []})
        text = "Remove the risk blocker: " + "; ".join(gi.risk_blockers)
        return _State(state.scores, state.confidences, state.weights, new_gi, state.available_hours), [text]
    if decision.gates["duplicate"] == "fail":
        target = cfg.gates.duplicate.min_differentiation_to_override
        cur = state.scores[Dimension.DIFFERENTIATION] or 0.0
        text = f"Differentiate from {gi.duplicate_product}: raise differentiation from {cur:g} to {target:g}"
        return _with_scores(state, {Dimension.DIFFERENTIATION: target}), [text]
    return state, []


def _what_would_make_go(
    state: _State, decision: _Decision, stability: Stability, cfg: VerdictConfig
) -> list[WhatIfChange]:
    if decision.label == VerdictLabel.GO and stability == Stability.STABLE:
        return []
    if decision.gates["evidence"] == "fail" or (decision.label == VerdictLabel.INSUFFICIENT_EVIDENCE):
        # Missing evidence cannot be fixed by changing the idea; the card lists what is missing.
        return []

    fixed, gate_texts = _gate_fixes(state, decision, cfg)
    fixed_decision = _decide(fixed, cfg)
    if gate_texts and fixed_decision.label == VerdictLabel.GO:
        stab = _stability(_sensitivity(fixed, fixed_decision, cfg))
        if stab == Stability.STABLE:
            return [
                WhatIfChange(
                    change=" and ".join(gate_texts),
                    new_score=round(fixed_decision.score or 0.0, 2),
                    new_verdict=fixed_decision.label,
                    new_stability=stab,
                )
            ]

    # Search single-dimension raises in fixed steps; smallest raise to a stable GO wins.
    step = cfg.whatif.step
    found: list[tuple[int, float, float, WhatIfChange]] = []
    for dim in ALL_DIMENSIONS:
        cur = fixed.scores[dim] or 0.0
        best_borderline: WhatIfChange | None = None
        n = 1
        while cur + n * step <= 5.0 + 1e-9:
            new_val = round(cur + n * step, 2)
            candidate = _with_scores(fixed, {dim: new_val})
            d = _decide(candidate, cfg)
            if d.label == VerdictLabel.GO:
                stab = _stability(_sensitivity(candidate, d, cfg))
                text = f"Raise {dim.value} from {cur:g} to {new_val:g}"
                if gate_texts:
                    text = " and ".join(gate_texts) + "; " + text
                change = WhatIfChange(
                    change=text,
                    dimension=dim,
                    from_value=cur,
                    to_value=new_val,
                    new_score=round(d.score or 0.0, 2),
                    new_verdict=d.label,
                    new_stability=stab,
                )
                if stab == Stability.STABLE:
                    found.append((0, new_val - cur, -fixed.weights[dim], change))
                    best_borderline = None
                    break
                if best_borderline is None:
                    best_borderline = change
            n += 1
        if best_borderline is not None:
            delta = (best_borderline.to_value or 0.0) - cur
            found.append((1, delta, -fixed.weights[dim], best_borderline))

    found.sort(key=lambda t: (t[0], t[1], t[2], ALL_DIMENSIONS.index(t[3].dimension or Dimension.DEMAND_PAIN)))
    return [c for *_, c in found[: cfg.whatif.max_suggestions]]


# ---------------------------------------------------------------- public API


def _effective_scores(
    req: VerdictRequest, cfg: VerdictConfig
) -> tuple[dict[Dimension, float | None], dict[Dimension, float], list[DimensionScore]]:
    by_dim = {s.dimension: s for s in req.scores}
    rules = cfg.challenge
    scores: dict[Dimension, float | None] = {}
    confs: dict[Dimension, float] = {}
    out: list[DimensionScore] = []
    for dim in ALL_DIMENSIONS:
        s = by_dim.get(dim)
        if s is None or not s.usable:
            scores[dim] = None
            confs[dim] = 0.0
            out.append(s or DimensionScore(dimension=dim, abstained=True, reason="no score returned"))
            continue
        n_obj = max(0, req.accepted_objections.get(dim, 0))
        penalty = min(rules.max_score_penalty, n_obj * rules.score_penalty_per_objection)
        new_score = max(0.0, (s.score or 0.0) - penalty)
        new_conf = max(0.0, s.confidence - n_obj * rules.confidence_penalty_per_objection)
        scores[dim] = new_score
        confs[dim] = new_conf
        out.append(s.model_copy(update={"score": new_score, "confidence": new_conf}))
    return scores, confs, out


def evaluate(req: VerdictRequest, cfg: VerdictConfig) -> Verdict:
    weights = dict(req.weights) if req.weights else dict(cfg.weights[req.profile.goal])
    if set(weights) != set(ALL_DIMENSIONS) or abs(sum(weights.values()) - 100) > 1e-6:
        raise ValueError("weights must name all six dimensions and add to 100")

    scores, confs, effective = _effective_scores(req, cfg)
    state = _State(scores, confs, weights, req.gate_inputs, req.profile.available_hours)
    decision = _decide(state, cfg)
    sensitivity = _sensitivity(state, decision, cfg)
    stability = _stability(sensitivity)
    whatif = _what_would_make_go(state, decision, stability, cfg)

    reasons = list(decision.reasons)
    if stability == Stability.BORDERLINE:
        reasons.append(f"BORDERLINE: {sensitivity.flipped} of {sensitivity.runs} sensitivity runs flip the verdict.")

    return Verdict(
        idea_id=req.idea_id,
        version=req.version,
        run_id=req.run_id,
        verdict=decision.label,
        stability=stability,
        score=None if decision.score is None else round(decision.score, 2),
        confidence=round(decision.confidence, 3),
        gates=decision.gates,
        gate_messages=decision.gate_messages,
        weights={d.value: round(w, 3) for d, w in weights.items()},
        thresholds={
            "T_go": cfg.thresholds.T_go,
            "T_no": cfg.thresholds.T_no,
            "floor": cfg.thresholds.floor,
            "min_confidence": cfg.confidence.min_confidence,
        },
        scores=effective,
        weakest_dimension=decision.weakest,
        reasons=reasons,
        missing=decision.missing,
        what_would_make_go=whatif,
        sensitivity=sensitivity,
        versions={
            "engine": cfg.engine_version,
            "config": cfg.config_version,
            "rubrics": req.rubric_version,
            "profile": str(req.profile.version),
        },
    )


def apply_whatif(req: WhatIfRequest, cfg: VerdictConfig) -> Verdict:
    """Apply concrete changes and return the verdict for the next version of the idea."""
    base = req.base
    new_scores: list[DimensionScore] = []
    for s in base.scores:
        if s.dimension in req.score_changes:
            new_scores.append(s.model_copy(update={"score": req.score_changes[s.dimension]}))
        else:
            new_scores.append(s)
    gi_update: dict[str, object] = {}
    if req.estimated_hours is not None:
        gi_update["estimated_hours"] = req.estimated_hours
    if req.remove_risk_blockers:
        gi_update["risk_blockers"] = []
    if req.clear_duplicate:
        gi_update["duplicate_product"] = None
    next_req = base.model_copy(
        update={
            "version": base.version + 1,
            "scores": new_scores,
            "gate_inputs": base.gate_inputs.model_copy(update=gi_update),
        }
    )
    return evaluate(next_req, cfg)
