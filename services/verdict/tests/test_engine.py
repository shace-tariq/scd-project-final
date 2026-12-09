"""Unit tests for M11: every gate, every threshold edge, sensitivity, challenge and what-if."""

from __future__ import annotations

import pytest

from idea_common.schemas import (
    ALL_DIMENSIONS,
    Dimension,
    DimensionScore,
    Goal,
    Stability,
    StudentProfile,
    VerdictLabel,
)
from verdict_engine.config import VerdictConfig, load_config
from verdict_engine.engine import (
    GateInputs,
    VerdictRequest,
    WhatIfRequest,
    apply_whatif,
    evaluate,
    shift_weight,
    weighted_score,
)

D = Dimension


@pytest.fixture(scope="module")
def cfg() -> VerdictConfig:
    return load_config()


def _scores(values: dict[Dimension, float], conf: dict[Dimension, float] | None = None) -> list[DimensionScore]:
    conf = conf or {}
    return [
        DimensionScore(
            dimension=d,
            score=values[d],
            confidence=conf.get(d, 0.8),
            evidence_ids=[f"card_{d.value}#c0"],
            rubric_version=f"{d.value}@v1",
        )
        for d in ALL_DIMENSIONS
    ]


def _profile(goal: Goal = Goal.PORTFOLIO, hours: float = 200) -> StudentProfile:
    return StudentProfile(user_id="u_1", hours_per_week=hours / 10, weeks_available=10, team_size=1, goal=goal)


def _req(
    values: dict[Dimension, float],
    *,
    goal: Goal = Goal.PORTFOLIO,
    conf: dict[Dimension, float] | None = None,
    n_sources: int = 5,
    n_platforms: int = 3,
    estimated_hours: float = 100,
    available_hours: float = 200,
    blockers: list[str] | None = None,
    duplicate: str | None = None,
    objections: dict[Dimension, int] | None = None,
) -> VerdictRequest:
    return VerdictRequest(
        idea_id="idea_1",
        run_id="run_1",
        profile=_profile(goal, available_hours),
        scores=_scores(values, conf),
        gate_inputs=GateInputs(
            n_sources=n_sources,
            n_platforms=n_platforms,
            estimated_hours=estimated_hours,
            risk_blockers=blockers or [],
            duplicate_product=duplicate,
        ),
        accepted_objections=objections or {},
    )


def _flat(value: float) -> dict[Dimension, float]:
    return {d: value for d in ALL_DIMENSIONS}


# Worked example from Description 5.4 (goal Portfolio). Risk is the least confident score.
EXAMPLE = {
    D.DEMAND_PAIN: 3.5,
    D.COMPETITION: 2.0,
    D.DIFFERENTIATION: 3.0,
    D.FEASIBILITY: 4.0,
    D.RISK: 3.5,
    D.LEARNING: 4.5,
}
EXAMPLE_CONF = {
    D.DEMAND_PAIN: 0.8,
    D.COMPETITION: 0.8,
    D.DIFFERENTIATION: 0.8,
    D.FEASIBILITY: 0.8,
    D.RISK: 0.6,
    D.LEARNING: 0.8,
}


# ---------------------------------------------------------------- worked example


def test_worked_example_first_result_is_go_borderline(cfg: VerdictConfig) -> None:
    v = evaluate(_req(EXAMPLE, conf=EXAMPLE_CONF), cfg)
    assert v.score == 70.5
    assert v.verdict == VerdictLabel.GO
    assert v.stability == Stability.BORDERLINE
    flip = next(f for f in v.sensitivity.flips if f.perturbation.startswith("weight feasibility -20%"))
    assert flip.score == pytest.approx(69.87, abs=0.01)
    assert flip.verdict == VerdictLabel.PIVOT


def test_worked_example_whatif_competition_gives_stable_go(cfg: VerdictConfig) -> None:
    base = _req(EXAMPLE, conf=EXAMPLE_CONF)
    v2 = apply_whatif(WhatIfRequest(base=base, score_changes={D.COMPETITION: 3.0}), cfg)
    assert v2.version == 2
    assert v2.score == 73.5
    assert v2.verdict == VerdictLabel.GO
    assert v2.stability == Stability.STABLE


def test_whatif_suggestions_reach_go_and_smallest_first(cfg: VerdictConfig) -> None:
    v = evaluate(_req(EXAMPLE, conf=EXAMPLE_CONF), cfg)
    assert v.what_would_make_go, "a borderline GO must get suggestions"
    first = v.what_would_make_go[0]
    assert first.new_verdict == VerdictLabel.GO
    assert first.new_stability == Stability.STABLE
    deltas = [
        (c.to_value or 0) - (c.from_value or 0) for c in v.what_would_make_go if c.new_stability == Stability.STABLE
    ]
    assert deltas == sorted(deltas)
    # Applying the top suggestion through the engine really gives a stable GO.
    assert first.dimension is not None and first.to_value is not None
    v2 = apply_whatif(
        WhatIfRequest(base=_req(EXAMPLE, conf=EXAMPLE_CONF), score_changes={first.dimension: first.to_value}), cfg
    )
    assert (v2.verdict, v2.stability) == (VerdictLabel.GO, Stability.STABLE)


def test_stable_go_has_no_whatif(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5)), cfg)
    assert (v.verdict, v.stability) == (VerdictLabel.GO, Stability.STABLE)
    assert v.what_would_make_go == []


# ---------------------------------------------------------------- evidence gate


@pytest.mark.parametrize(("n_sources", "n_platforms"), [(2, 3), (5, 1), (0, 0)])
def test_evidence_gate_fails(cfg: VerdictConfig, n_sources: int, n_platforms: int) -> None:
    v = evaluate(_req(_flat(4.5), n_sources=n_sources, n_platforms=n_platforms), cfg)
    assert v.verdict == VerdictLabel.INSUFFICIENT_EVIDENCE
    assert v.gates["evidence"] == "fail"
    assert v.missing
    assert v.score is None
    assert v.what_would_make_go == []


def test_evidence_gate_passes_at_exact_minimum(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), n_sources=3, n_platforms=2), cfg)
    assert v.gates["evidence"] == "pass"


def test_abstained_dimension_gives_insufficient_and_names_it(cfg: VerdictConfig) -> None:
    req = _req(_flat(4.5))
    req.scores[1] = DimensionScore(dimension=D.COMPETITION, abstained=True)
    v = evaluate(req, cfg)
    assert v.verdict == VerdictLabel.INSUFFICIENT_EVIDENCE
    assert any("competition" in m for m in v.missing)


def test_score_without_evidence_ids_counts_as_abstained(cfg: VerdictConfig) -> None:
    req = _req(_flat(4.5))
    req.scores[0] = DimensionScore(dimension=D.DEMAND_PAIN, score=5, confidence=0.9, evidence_ids=[])
    v = evaluate(req, cfg)
    assert v.verdict == VerdictLabel.INSUFFICIENT_EVIDENCE
    assert any("demand_pain" in m for m in v.missing)


def test_missing_dimension_counts_as_abstained(cfg: VerdictConfig) -> None:
    req = _req(_flat(4.5))
    req.scores = [s for s in req.scores if s.dimension != D.RISK]
    v = evaluate(req, cfg)
    assert v.verdict == VerdictLabel.INSUFFICIENT_EVIDENCE


# ---------------------------------------------------------------- feasibility gate


def test_feasibility_gate_fails_and_states_gap(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), estimated_hours=250, available_hours=200), cfg)
    assert v.verdict == VerdictLabel.NO_GO
    assert v.gates["feasibility"] == "fail"
    assert "short by 50 h" in v.gate_messages["feasibility"]
    assert v.what_would_make_go and "Cut scope" in v.what_would_make_go[0].change


def test_feasibility_gate_passes_when_equal(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), estimated_hours=200, available_hours=200), cfg)
    assert v.gates["feasibility"] == "pass"


def test_same_idea_differs_by_student_hours(cfg: VerdictConfig) -> None:
    team = evaluate(_req(_flat(4.5), estimated_hours=150, available_hours=200), cfg)
    solo = evaluate(_req(_flat(4.5), estimated_hours=150, available_hours=20), cfg)
    assert team.verdict == VerdictLabel.GO
    assert solo.verdict == VerdictLabel.NO_GO


# ---------------------------------------------------------------- risk gate


def test_risk_gate_fails_and_names_blocker(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), blockers=["stores medical records without consent"]), cfg)
    assert v.verdict == VerdictLabel.NO_GO
    assert v.gates["risk"] == "fail"
    assert "medical records" in v.gate_messages["risk"]


# ---------------------------------------------------------------- duplicate gate


def test_duplicate_gate_fails_and_names_product(cfg: VerdictConfig) -> None:
    values = _flat(4.5) | {D.DIFFERENTIATION: 2.5}
    v = evaluate(_req(values, duplicate="Notion"), cfg)
    assert v.verdict == VerdictLabel.NO_GO
    assert v.gates["duplicate"] == "fail"
    assert "Notion" in v.gate_messages["duplicate"]
    assert v.what_would_make_go and "differentiation" in v.what_would_make_go[0].change


def test_duplicate_gate_overridden_by_differentiation(cfg: VerdictConfig) -> None:
    values = _flat(4.5) | {D.DIFFERENTIATION: 3.0}
    v = evaluate(_req(values, duplicate="Notion"), cfg)
    assert v.gates["duplicate"] == "pass"


def test_gates_run_in_order(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), n_sources=1, estimated_hours=999, blockers=["x"]), cfg)
    assert v.verdict == VerdictLabel.INSUFFICIENT_EVIDENCE
    assert v.gates == {
        "evidence": "fail",
        "feasibility": "not_checked",
        "risk": "not_checked",
        "duplicate": "not_checked",
    }


# ---------------------------------------------------------------- thresholds (all-equal scores -> score = 20 x value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (3.5, VerdictLabel.GO),  # exactly T_go = 70
        (3.4995, VerdictLabel.PIVOT),  # just under T_go
        (2.5, VerdictLabel.PIVOT),  # exactly T_no = 50
        (2.4995, VerdictLabel.NO_GO),  # just under T_no
        (0.0, VerdictLabel.NO_GO),
    ],
)
def test_threshold_edges(cfg: VerdictConfig, value: float, expected: VerdictLabel) -> None:
    v = evaluate(_req(_flat(value), conf=dict.fromkeys(ALL_DIMENSIONS, 0.9)), cfg)
    assert v.verdict == expected


def test_floor_breach_turns_go_into_pivot_and_names_it(cfg: VerdictConfig) -> None:
    values = _flat(5.0) | {D.COMPETITION: 1.4}
    v = evaluate(_req(values), cfg)
    assert v.score is not None and v.score >= 70
    assert v.verdict == VerdictLabel.PIVOT
    assert v.weakest_dimension == D.COMPETITION
    assert "competition" in v.reasons[0]


def test_floor_at_exact_value_is_not_a_breach(cfg: VerdictConfig) -> None:
    values = _flat(5.0) | {D.COMPETITION: 1.5}
    v = evaluate(_req(values), cfg)
    assert v.verdict == VerdictLabel.GO


def test_floor_ignores_learning(cfg: VerdictConfig) -> None:
    values = _flat(5.0) | {D.LEARNING: 0.5}
    v = evaluate(_req(values), cfg)
    assert v.verdict == VerdictLabel.GO


def test_floor_breach_with_low_score_is_no_go(cfg: VerdictConfig) -> None:
    values = _flat(2.0) | {D.COMPETITION: 1.0}
    v = evaluate(_req(values), cfg)
    assert v.verdict == VerdictLabel.NO_GO


# ---------------------------------------------------------------- confidence


def test_confidence_formula(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), conf=dict.fromkeys(ALL_DIMENSIONS, 0.6), n_sources=4), cfg)
    assert v.confidence == pytest.approx(0.7 * 0.6 + 0.3 * 0.8)


def test_low_confidence_gives_insufficient_evidence(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), conf=dict.fromkeys(ALL_DIMENSIONS, 0.2), n_sources=3), cfg)
    assert v.confidence < 0.5
    assert v.verdict == VerdictLabel.INSUFFICIENT_EVIDENCE
    assert any("confidence" in m for m in v.missing)


# ---------------------------------------------------------------- challenge


def test_one_accepted_objection_lowers_score_and_confidence(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.0), objections={D.DEMAND_PAIN: 1}), cfg)
    s = next(x for x in v.scores if x.dimension == D.DEMAND_PAIN)
    assert s.score == pytest.approx(3.5)
    assert s.confidence == pytest.approx(0.7)


def test_objection_penalty_is_capped(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.0), objections={D.DEMAND_PAIN: 5}), cfg)
    s = next(x for x in v.scores if x.dimension == D.DEMAND_PAIN)
    assert s.score == pytest.approx(3.0)


# ---------------------------------------------------------------- sensitivity and helpers


def test_sensitivity_runs_every_weight_both_ways_plus_score(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5)), cfg)
    assert v.sensitivity.runs == 14
    assert v.sensitivity.flipped == 0


def test_no_sensitivity_when_a_gate_decides(cfg: VerdictConfig) -> None:
    v = evaluate(_req(_flat(4.5), blockers=["x"]), cfg)
    assert v.sensitivity.runs == 0


def test_shift_weight_keeps_total_and_shares_in_proportion(cfg: VerdictConfig) -> None:
    w = cfg.weights[Goal.PORTFOLIO]
    shifted = shift_weight(w, D.FEASIBILITY, 0.8)
    assert sum(shifted.values()) == pytest.approx(100)
    assert shifted[D.FEASIBILITY] == pytest.approx(20)
    assert shifted[D.DEMAND_PAIN] == pytest.approx(16)
    assert shifted[D.LEARNING] == pytest.approx(21.333, abs=1e-3)


def test_weighted_score_matches_example(cfg: VerdictConfig) -> None:
    assert weighted_score(dict(EXAMPLE), cfg.weights[Goal.PORTFOLIO]) == pytest.approx(70.5)


def test_same_input_same_output(cfg: VerdictConfig) -> None:
    a = evaluate(_req(EXAMPLE, conf=EXAMPLE_CONF), cfg).model_dump_json()
    b = evaluate(_req(EXAMPLE, conf=EXAMPLE_CONF), cfg).model_dump_json()
    assert a == b


def test_invalid_weight_override_rejected(cfg: VerdictConfig) -> None:
    req = _req(_flat(4.0))
    req.weights = dict.fromkeys(ALL_DIMENSIONS, 10.0)
    with pytest.raises(ValueError):
        evaluate(req, cfg)


def test_config_rejects_weights_not_adding_to_100(cfg: VerdictConfig) -> None:
    raw = cfg.model_dump(mode="json")
    raw["weights"]["startup"]["learning"] = 50
    with pytest.raises(ValueError):
        VerdictConfig.model_validate(raw)


def test_goal_changes_weights(cfg: VerdictConfig) -> None:
    values = {D.DEMAND_PAIN: 5, D.COMPETITION: 5, D.DIFFERENTIATION: 5, D.FEASIBILITY: 2, D.RISK: 4, D.LEARNING: 2}
    startup = evaluate(_req(values, goal=Goal.STARTUP), cfg)
    course = evaluate(_req(values, goal=Goal.COURSE_PROJECT), cfg)
    assert startup.score is not None and course.score is not None
    assert startup.score > course.score
