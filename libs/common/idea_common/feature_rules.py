"""Feature rules: a score per dimension from numbers computed in code (used by M9 blending and M10 fallback)."""

from __future__ import annotations

from .schemas import Dimension


def _clamp(x: float) -> float:
    return max(0.0, min(5.0, round(x * 2) / 2))


def rule_score(dim: Dimension, f: dict[str, float]) -> tuple[float, float, str]:
    """Score from computed features only. Returns (score, confidence, reason)."""
    g = f.get
    if dim == Dimension.DEMAND_PAIN:
        s = (
            1.0 * min(g("n_sources", 0), 5) * 0.55
            + 0.6 * min(g("n_platforms", 0), 3)
            + 0.4 * min(g("complaint_count", 0), 3)
            + 1.5 * max(-0.3, min(g("trend_growth", 0), 0.5))
        )
        return (
            _clamp(s),
            0.55,
            f"{g('n_sources', 0):g} sources on {g('n_platforms', 0):g} platforms, {g('complaint_count', 0):g} complaints",
        )
    if dim == Dimension.COMPETITION:
        s = 5.0 - 0.45 * min(g("n_competitors", 0), 8) - 2.5 * max(0.0, g("top_similarity", 0) - 0.6)
        return (
            _clamp(s),
            0.55,
            f"{g('n_competitors', 0):g} similar products, nearest similarity {g('top_similarity', 0):.2f}",
        )
    if dim == Dimension.DIFFERENTIATION:
        s = (
            1.5
            + 0.6 * min(g("gap_count", 0), 4)
            + 0.3 * min(g("complaint_count", 0), 3)
            - 3.0 * max(0.0, g("top_similarity", 0) - 0.7)
        )
        return (
            _clamp(s),
            0.5,
            f"{g('gap_count', 0):g} gaps found, nearest product similarity {g('top_similarity', 0):.2f}",
        )
    if dim == Dimension.FEASIBILITY:
        ratio = g("hours_ratio", 1.0)
        s = 5.0 - 3.2 * max(0.0, ratio - 0.4) + 1.0 * (g("skill_overlap", 0) - 0.5) - 1.0 * g("compute_need", 0)
        return _clamp(s), 0.6, f"needs about {g('estimated_hours', 0):g} h of {g('available_hours', 0):g} h available"
    if dim == Dimension.RISK:
        s = (
            5.0
            - 1.0 * min(g("sensitive_terms", 0), 3)
            - 0.8 * min(g("platform_dependencies", 0), 2)
            - 5.0 * min(g("blockers", 0), 1)
        )
        return (
            _clamp(s),
            0.6,
            f"{g('sensitive_terms', 0):g} sensitive areas, {g('platform_dependencies', 0):g} platform dependencies",
        )
    s = 2.0 + 1.0 * min(g("interest_overlap", 0), 2) + 0.5 * min(g("new_skills", 0), 2) + 0.5 * g("demo_value", 0)
    return _clamp(s), 0.55, f"{g('interest_overlap', 0):g} interests matched, {g('new_skills', 0):g} new skills"
