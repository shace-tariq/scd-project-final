"""M9 validation agents. Four scorers, each with its own retrieval, features (computed in code) and rubric(s).

    demand       -> demand_pain
    competition  -> competition, differentiation   (also finds a duplicate product for the gate)
    feasibility  -> feasibility, learning          (also estimates build hours for the gate)
    risk         -> risk                           (also names hard blockers for the gate)

A scorer with no relevant evidence abstains; the verdict engine then reports INSUFFICIENT_EVIDENCE.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, Field

from idea_common.feature_rules import rule_score
from idea_common.schemas import Dimension, DimensionScore

SCORERS = ("demand", "competition", "feasibility", "risk")

SENSITIVE = {
    "health": r"\b(health|medical|patient|symptom|diagnos\w*|therapy|mental)\b",
    "minors": r"\b(child|children|kids?|minors?|teen\w*|school ?kids)\b",
    "finance": r"\b(bank\w*|loan|credit|invest\w*|trading|crypto|payments?)\b",
    "personal_data": r"\b(location|biometric|face recognition|personal data|contacts|private messages?)\b",
    "legal": r"\b(legal advice|lawyer|contract review|immigration)\b",
    "dating": r"\b(dating|hookup)\b",
}
PLATFORMS = r"\b(instagram|tiktok|twitter|x api|whatsapp|linkedin|facebook|openai api|chatgpt api|shopify|discord|reddit api|youtube api|spotify api|amazon)\b"
BLOCKERS = {
    "medical diagnosis without clinical oversight": r"\b(diagnos\w+ (disease|cancer|illness)|replace (a )?doctor|prescri\w+ medic\w*)\b",
    "scraping personal profiles from platforms that forbid it": r"\bscrap\w* (linkedin|facebook|instagram) (profiles?|users?|data)\b",
    "gambling or betting product": r"\b(gambling|betting|casino)\b",
    "weapons or violence": r"\b(weapons?|explosives?|firearms?)\b",
    "deepfakes or impersonation": r"\b(deepfakes?|impersonat\w+|voice clon\w+ of (real|famous) people)\b",
    "bypassing paywalls, DRM or security": r"\b(bypass\w* (paywalls?|drm|captcha)|crack\w* (software|passwords?))\b",
}
COMPONENTS = {
    "auth": (r"\b(login|accounts?|users?|sign ?up|profiles?)\b", 12, "backend"),
    "frontend": (r"\b(app|dashboard|website|web|ui|interface|extension)\b", 25, "frontend"),
    "mobile": (r"\b(mobile|ios|android|phone)\b", 40, "mobile"),
    "payments": (r"\b(payments?|subscriptions?|billing|checkout|stripe)\b", 15, "payments"),
    "ml": (r"\b(ai|ml|machine learning|model|llm|gpt|classif\w+|predict\w+|recommend\w*)\b", 30, "ml"),
    "training": (r"\b(train\w*|fine-?tun\w+|dataset)\b", 40, "ml"),
    "realtime": (r"\b(real-?time|live|chat|multiplayer|collaborat\w+)\b", 25, "backend"),
    "integrations": (r"\b(integrat\w+|sync\w*|api|calendar|slack|notion|google)\b", 15, "backend"),
    "scraping": (r"\b(scrap\w+|crawl\w*|monitor\w*)\b", 15, "backend"),
    "data": (r"\b(analytics|reports?|charts?|data|tracking|track)\b", 15, "data"),
    "hardware": (r"\b(hardware|iot|sensor|arduino|raspberry)\b", 50, "hardware"),
    "video": (r"\b(video|audio|speech|voice|image generation)\b", 30, "ml"),
}
SKILL_ALIASES = {
    "frontend": {"react", "vue", "svelte", "javascript", "typescript", "html", "css", "frontend", "nextjs", "angular"},
    "backend": {
        "python",
        "node",
        "nodejs",
        "java",
        "go",
        "django",
        "flask",
        "fastapi",
        "express",
        "backend",
        "sql",
        "postgres",
        "spring",
        "php",
        "ruby",
    },
    "mobile": {"flutter", "react native", "kotlin", "swift", "android", "ios", "mobile"},
    "ml": {"ml", "pytorch", "tensorflow", "machine learning", "ai", "nlp", "llm", "data science"},
    "data": {"sql", "pandas", "data", "analytics", "python"},
    "payments": {"stripe", "payments"},
    "hardware": {"arduino", "embedded", "c", "c++", "iot"},
}


class Deps(Protocol):
    def search(self, query: str, k: int = 10, kinds: list[str] | None = None) -> list[dict[str, Any]]: ...
    def similar(self, text: str, k: int = 10, kinds: list[str] | None = None) -> list[dict[str, Any]]: ...
    def niche_of(self, card_id: str) -> dict[str, Any] | None: ...
    def gaps(self, niche_id: str, limit: int = 20) -> list[dict[str, Any]]: ...
    def score(
        self,
        dimension: Dimension,
        idea: str,
        profile: dict[str, Any],
        evidence: list[dict[str, Any]],
        features: dict[str, float],
    ) -> dict[str, Any]: ...


class ScorerRequest(BaseModel):
    idea: str = Field(min_length=3, max_length=4000)
    profile: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None


class ScorerResult(BaseModel):
    scorer: str
    scores: list[DimensionScore]
    evidence: list[dict[str, Any]]
    features: dict[str, float]
    facts: dict[str, Any] = Field(default_factory=dict)
    calls: list[dict[str, Any]] = Field(default_factory=list)  # tool and model calls, for the trace


@dataclass
class Settings:
    min_sim: float = float(os.environ.get("EVIDENCE_MIN_SIM", "0.55"))
    competitor_sim: float = float(os.environ.get("COMPETITOR_MIN_SIM", "0.62"))
    duplicate_sim: float = float(os.environ.get("DUPLICATE_MIN_SIM", "0.85"))
    model_weight: float = float(os.environ.get("MODEL_WEIGHT", "0.6"))


def _avail_hours(profile: dict[str, Any]) -> float:
    return (
        float(profile.get("hours_per_week", 10))
        * float(profile.get("weeks_available", 12))
        * int(profile.get("team_size", 1))
    )


def _ev(h: dict[str, Any]) -> dict[str, Any]:
    return {
        "evidence_id": h["evidence_id"],
        "quote": h.get("quote", ""),
        "source": h.get("source", ""),
        "url": h.get("url", ""),
        "card_id": h.get("card_id", ""),
        "name": h.get("name", ""),
        "platforms": h.get("platforms", [h.get("source", "")]),
        "similarity": h.get("similarity", 0.0),
    }


def _sim_to_ev(s: dict[str, Any]) -> dict[str, Any]:
    src = s.get("sources") or [{"platform": "unknown", "url": ""}]
    return {
        "evidence_id": f"{s['card_id']}#c0",
        "quote": f"{s['name']}: {s.get('one_liner', '')}",
        "source": src[0]["platform"],
        "url": src[0]["url"],
        "card_id": s["card_id"],
        "name": s["name"],
        "platforms": sorted({x["platform"] for x in src}),
        "similarity": s.get("similarity", 0.0),
    }


def _blend(resp: dict[str, Any], features: dict[str, float], dim: Dimension, st: Settings) -> DimensionScore:
    """Final score = model judgment blended with the feature rule (both under the same rubric)."""
    ds = DimensionScore.model_validate(resp["score"])
    if ds.abstained or ds.score is None or resp.get("backend") in ("rules", "none"):
        return ds
    rule, _, _ = rule_score(dim, features)
    blended = st.model_weight * ds.score + (1 - st.model_weight) * rule
    return ds.model_copy(
        update={"score": round(blended * 2) / 2, "reason": ds.reason + f" (blended with feature rule {rule:g})"}
    )


def _score(
    deps: Deps,
    dim: Dimension,
    req: ScorerRequest,
    evidence: list[dict[str, Any]],
    features: dict[str, float],
    st: Settings,
    calls: list[dict[str, Any]],
) -> DimensionScore:
    resp = deps.score(dim, req.idea, req.profile, evidence, features)
    calls.append(
        {
            "kind": "llm_call",
            "tool": "scorer/score",
            "dimension": dim.value,
            "backend": resp.get("backend"),
            "fallbacks": resp.get("fallbacks", []),
            **resp.get("usage", {}),
        }
    )
    return _blend(resp, features, dim, st)


def _unique_cards(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out = []
    for h in hits:
        if h["card_id"] not in seen:
            seen.add(h["card_id"])
            out.append(h)
    return out


# ---------------------------------------------------------------- the four scorers


def demand(req: ScorerRequest, deps: Deps, st: Settings) -> ScorerResult:
    calls: list[dict[str, Any]] = []
    hits = deps.search(req.idea, k=12)
    pain = deps.search(req.idea + " problem frustrating I wish missing", k=8, kinds=["complaint", "article"])
    calls += [
        {"kind": "tool_call", "tool": "kb/search", "results": len(hits)},
        {"kind": "tool_call", "tool": "kb/search(pain)", "results": len(pain)},
    ]
    relevant = _unique_cards([h for h in hits + pain if h.get("similarity", 0) >= st.min_sim])
    platforms = {p for h in relevant for p in (h.get("platforms") or [h.get("source")])}
    complaints = [
        h
        for h in relevant
        if h.get("kind") == "complaint"
        or re.search(r"\b(wish|frustrat|annoy|pain|hate|struggl|missing|need)\w*", h.get("quote", ""), re.I)
    ]
    trend = 0.0
    if relevant:
        niche = deps.niche_of(relevant[0]["card_id"])
        calls.append({"kind": "tool_call", "tool": "analyst/niche-of"})
        trend = float(niche.get("trend_slope", 0.0)) if niche else 0.0
    feats = {
        "n_sources": float(len(relevant)),
        "n_platforms": float(len(platforms)),
        "complaint_count": float(len(complaints)),
        "trend_growth": trend,
        "engagement": float(sum(1 for h in relevant if h.get("score", 0) and h.get("score", 0) > 0)),
    }
    evidence = [_ev(h) for h in relevant[:8]]
    s = _score(deps, Dimension.DEMAND_PAIN, req, evidence, feats, st, calls)
    return ScorerResult(
        scorer="demand",
        scores=[s],
        evidence=evidence,
        features=feats,
        facts={"sources": [e["card_id"] for e in evidence], "platforms": sorted(platforms)},
        calls=calls,
    )


def competition(req: ScorerRequest, deps: Deps, st: Settings) -> ScorerResult:
    calls: list[dict[str, Any]] = []
    sims = deps.similar(req.idea, k=10, kinds=["product", "repo"])
    calls.append({"kind": "tool_call", "tool": "kb/similar", "results": len(sims)})
    competitors = [s for s in sims if s["similarity"] >= st.competitor_sim]
    top = sims[0] if sims else None
    top_sim = float(top["similarity"]) if top else 0.0
    gaps: list[dict[str, Any]] = []
    if top:
        niche = deps.niche_of(top["card_id"])
        calls.append({"kind": "tool_call", "tool": "analyst/niche-of"})
        if niche:
            gaps = deps.gaps(niche["id"], limit=10)
            calls.append({"kind": "tool_call", "tool": "analyst/gaps", "results": len(gaps)})
    pain = [
        h
        for h in deps.search(req.idea + " missing feature wish alternative", k=6, kinds=["complaint", "article"])
        if h.get("similarity", 0) >= st.min_sim
    ]
    feats = {
        "n_competitors": float(len(competitors)),
        "top_similarity": round(top_sim, 3),
        "competitor_engagement": float(len(competitors)),
        "gap_count": float(len(gaps) + len(pain)),
        "complaint_count": float(len(pain)),
    }
    comp_ev = [_sim_to_ev(s) for s in (competitors or sims[:3])[:6] if s["similarity"] >= st.min_sim]
    gap_ev = [
        {
            "evidence_id": g["evidence_id"],
            "quote": g["text"],
            "source": "gap",
            "url": g.get("url", ""),
            "card_id": g["card_id"],
            "name": g.get("card", ""),
            "platforms": [],
            "similarity": 0.0,
        }
        for g in gaps[:4]
    ] + [_ev(h) for h in pain[:3]]
    duplicate = top["name"] if top and top_sim >= st.duplicate_sim else None
    s_comp = _score(deps, Dimension.COMPETITION, req, comp_ev, feats, st, calls)
    s_diff = _score(deps, Dimension.DIFFERENTIATION, req, comp_ev[:3] + gap_ev, feats, st, calls)
    return ScorerResult(
        scorer="competition",
        scores=[s_comp, s_diff],
        evidence=comp_ev + gap_ev,
        features=feats,
        facts={
            "duplicate_product": duplicate,
            "competitors": [s["name"] for s in competitors[:5]],
            "sources": [e["card_id"] for e in comp_ev],
        },
        calls=calls,
    )


def estimate_effort(idea: str, profile: dict[str, Any]) -> dict[str, Any]:
    text = idea.lower()
    hours = 20.0  # setup, deployment, docs
    needed: set[str] = set()
    parts = []
    for name, (rx, h, skill) in COMPONENTS.items():
        if re.search(rx, text):
            hours += h
            needed.add(skill)
            parts.append(name)
    skills = {s.lower() for s in profile.get("skills", [])}
    have = {area for area, aliases in SKILL_ALIASES.items() if skills & aliases}
    missing = sorted(needed - have)
    hours *= 1 + 0.25 * len(missing)  # learning time
    compute_need = 1.0 if "training" in parts and profile.get("compute", "laptop") == "laptop" else 0.0
    return {
        "estimated_hours": round(hours),
        "components": parts,
        "needed": sorted(needed),
        "missing_skills": missing,
        "skill_overlap": (len(needed & have) / len(needed)) if needed else 1.0,
        "compute_need": compute_need,
    }


def feasibility(req: ScorerRequest, deps: Deps, st: Settings) -> ScorerResult:
    calls: list[dict[str, Any]] = []
    est = estimate_effort(req.idea, req.profile)
    calls.append({"kind": "decision", "tool": "estimate_effort", "estimated_hours": est["estimated_hours"]})
    avail = _avail_hours(req.profile)
    refs = [s for s in deps.similar(req.idea, k=5, kinds=["product", "repo"]) if s["similarity"] >= st.min_sim]
    calls.append({"kind": "tool_call", "tool": "kb/similar", "results": len(refs)})
    interests = {i.lower() for i in req.profile.get("interests", [])}
    idea_words = set(re.findall(r"[a-z]+", req.idea.lower()))
    feats = {
        "estimated_hours": float(est["estimated_hours"]),
        "available_hours": avail,
        "hours_ratio": round(est["estimated_hours"] / avail, 3) if avail else 9.0,
        "skill_overlap": round(est["skill_overlap"], 3),
        "compute_need": est["compute_need"],
        "interest_overlap": float(len(interests & idea_words)),
        "new_skills": float(len(est["missing_skills"])),
        "demo_value": 1.0 if {"frontend", "mobile"} & set(est["needed"]) else 0.5,
    }
    evidence = [_sim_to_ev(s) for s in refs[:4]]
    s_feas = _score(deps, Dimension.FEASIBILITY, req, evidence, feats, st, calls)
    s_learn = _score(deps, Dimension.LEARNING, req, evidence, feats, st, calls)
    return ScorerResult(
        scorer="feasibility",
        scores=[s_feas, s_learn],
        evidence=evidence,
        features=feats,
        facts={
            "estimated_hours": est["estimated_hours"],
            "components": est["components"],
            "missing_skills": est["missing_skills"],
        },
        calls=calls,
    )


def risk(req: ScorerRequest, deps: Deps, st: Settings) -> ScorerResult:
    calls: list[dict[str, Any]] = []
    text = req.idea.lower()
    sensitive = [k for k, rx in SENSITIVE.items() if re.search(rx, text)]
    platforms = sorted(set(re.findall(PLATFORMS, text)))
    blockers = [name for name, rx in BLOCKERS.items() if re.search(rx, text)]
    hits = [
        h
        for h in deps.search(req.idea + " privacy legal terms of service ban data", k=6)
        if h.get("similarity", 0) >= st.min_sim
    ]
    hits = hits or [h for h in deps.search(req.idea, k=4) if h.get("similarity", 0) >= st.min_sim]
    calls.append({"kind": "tool_call", "tool": "kb/search(risk)", "results": len(hits)})
    feats = {
        "sensitive_terms": float(len(sensitive)),
        "platform_dependencies": float(len(platforms)),
        "blockers": float(len(blockers)),
    }
    evidence = [_ev(h) for h in _unique_cards(hits)[:4]]
    s = _score(deps, Dimension.RISK, req, evidence, feats, st, calls)
    return ScorerResult(
        scorer="risk",
        scores=[s],
        evidence=evidence,
        features=feats,
        facts={"risk_blockers": blockers, "sensitive": sensitive, "platforms": platforms},
        calls=calls,
    )


REGISTRY: dict[str, Callable[[ScorerRequest, Deps, Settings], ScorerResult]] = {
    "demand": demand,
    "competition": competition,
    "feasibility": feasibility,
    "risk": risk,
}


def gate_facts(results: list[ScorerResult]) -> dict[str, Any]:
    """Combine scorer facts into the verdict engine's gate inputs."""
    cards: set[str] = set()
    platforms: Counter[str] = Counter()
    for r in results:
        for e in r.evidence:
            if e.get("source") in ("gap", "") or not e.get("card_id"):
                continue
            if e["card_id"] not in cards:
                cards.add(e["card_id"])
                for p in e.get("platforms") or [e["source"]]:
                    platforms[p] += 1
    by = {r.scorer: r for r in results}
    return {
        "n_sources": len(cards),
        "n_platforms": len(platforms),
        "estimated_hours": float(by["feasibility"].facts.get("estimated_hours", 0)) if "feasibility" in by else 0.0,
        "risk_blockers": by["risk"].facts.get("risk_blockers", []) if "risk" in by else [],
        "duplicate_product": by["competition"].facts.get("duplicate_product") if "competition" in by else None,
    }
