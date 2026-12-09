"""M8 Idea Generator: Ideator, Gap Analyst and Skeptic debate in at most N rounds.

Every idea cites gap evidence. The Skeptic's objections only count if the critic (M12) accepts their
evidence; an idea defeated by an accepted objection is dropped with the reason and evidence kept.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, Field

from idea_common.llm import ChatModel, LLMError, chat_json
from idea_common.registry import prompt, prompt_ref
from idea_common.relevance import is_relevant
from idea_common.sanitize import fence, sanitize


class Deps(Protocol):
    def match_niches(self, interests: list[str], skills: list[str], wish: str, limit: int) -> list[dict[str, Any]]: ...
    def gaps(self, niche_id: str, limit: int) -> list[dict[str, Any]]: ...
    def search(self, query: str, k: int, kinds: list[str] | None = None) -> list[dict[str, Any]]: ...
    def similar(self, text: str, k: int) -> list[dict[str, Any]]: ...
    def check(self, claims: list[dict[str, Any]]) -> list[dict[str, Any]]: ...


class Idea(BaseModel):
    title: str
    pitch: str
    customer: str = ""
    niche: str | None = None
    niche_name: str | None = None
    gap_evidence_ids: list[str] = Field(default_factory=list)
    gaps: list[dict[str, Any]] = Field(default_factory=list)
    objections: list[dict[str, Any]] = Field(default_factory=list)
    rounds_survived: int = 0
    revisions: list[str] = Field(default_factory=list)


class DiscoverRequest(BaseModel):
    profile: dict[str, Any] = Field(default_factory=dict)
    wish: str = ""
    n_ideas: int = Field(default=4, ge=1, le=8)
    max_rounds: int = Field(default=3, ge=1, le=3)


class DiscoverResult(BaseModel):
    ideas: list[Idea]
    dropped: list[dict[str, Any]]
    niches: list[dict[str, Any]]
    rounds: int
    log: list[dict[str, Any]]
    prompts: dict[str, str]


class IdeatorReply(BaseModel):
    ideas: list[dict[str, Any]]


class SkepticReply(BaseModel):
    objections: list[dict[str, Any]]


@dataclass
class Settings:
    min_sim: float = 0.6
    defeat_sim: float = 0.86


def _customer(profile: dict[str, Any], niche: dict[str, Any]) -> str:
    interests = profile.get("interests") or []
    return interests[0] if interests else (niche.get("keywords") or ["users"])[0] + " users"


def _gap_to_pitch(gap: str) -> str:
    g = re.sub(
        r"^(i wish( there was| it had| i could)?|is there (an?|any) (tool|app|way|service)( that| to| for)?|looking for (an?|a better)|alternative to)\s*",
        "",
        gap.strip(),
        flags=re.I,
    )
    g = g.rstrip(" .?!")
    return g[:140] or gap[:140]


def ideator_offline(
    niches: list[dict[str, Any]], gaps_by_niche: dict[str, list[dict[str, Any]]], profile: dict[str, Any], n: int
) -> list[Idea]:
    """Template ideator used when no model is configured: one idea per gap, round-robin over niches."""
    ideas: list[Idea] = []
    used: set[str] = set()
    i = 0
    while len(ideas) < n and any(gaps_by_niche.values()) and i < 50:
        for niche in niches:
            gs = [g for g in gaps_by_niche.get(niche["id"], []) if g["evidence_id"] not in used]
            if not gs:
                continue
            g = gs[0]
            used.add(g["evidence_id"])
            kw = (niche.get("keywords") or ["tool"])[0]
            cust = _customer(profile, niche)
            pitch = _gap_to_pitch(g["text"])
            ideas.append(
                Idea(
                    title=f"{kw.title()} helper: {pitch[:48]}",
                    pitch=f"A {kw} tool for {cust} that addresses: {pitch}.",
                    customer=cust,
                    niche=niche["id"],
                    niche_name=niche.get("name"),
                    gap_evidence_ids=[g["evidence_id"]],
                    gaps=[g],
                )
            )
            if len(ideas) >= n:
                break
        i += 1
    return ideas


def ideator_llm(
    model: ChatModel,
    niches: list[dict[str, Any]],
    gaps_by_niche: dict[str, list[dict[str, Any]]],
    profile: dict[str, Any],
    n: int,
) -> list[Idea]:
    gap_lines = "\n".join(
        f"[{g['evidence_id']}] niche={nid}: {sanitize(g['text']).text}"
        for nid, gs in gaps_by_niche.items()
        for g in gs[:6]
    )
    prof = {
        k: profile.get(k) for k in ("skills", "hours_per_week", "weeks_available", "team_size", "goal", "interests")
    }
    reply, _ = chat_json(
        model,
        prompt("ideator"),
        f"PROFILE: {prof}\nNICHES: {[{'id': x['id'], 'name': x['name'], 'status': x['status']} for x in niches]}\nN_IDEAS: {n}\nGAPS:\n{fence(gap_lines)}",
        IdeatorReply,
        max_tokens=900,
    )
    valid_ids = {g["evidence_id"]: g for gs in gaps_by_niche.values() for g in gs}
    out = []
    for d in reply.ideas[:n]:
        ids = [e for e in d.get("gap_evidence_ids", []) if e in valid_ids]
        if not ids:  # an idea that cites no real gap is not allowed
            continue
        out.append(
            Idea(
                title=str(d.get("title", ""))[:120],
                pitch=str(d.get("pitch", ""))[:400],
                customer=str(d.get("customer", "")),
                niche=d.get("niche"),
                gap_evidence_ids=ids,
                gaps=[valid_ids[e] for e in ids],
            )
        )
    return out


def gap_analyst(idea: Idea, deps: Deps, st: Settings) -> Idea:
    hits = [
        h
        for h in deps.search(idea.pitch + " missing wish frustrating", k=6, kinds=["complaint", "article"])
        if is_relevant(h, st.min_sim)
    ]
    for h in hits[:3]:
        if h["evidence_id"] not in idea.gap_evidence_ids:
            idea.gap_evidence_ids.append(h["evidence_id"])
            idea.gaps.append(
                {
                    "text": h["quote"][:200],
                    "evidence_id": h["evidence_id"],
                    "card_id": h["card_id"],
                    "url": h.get("url", ""),
                }
            )
    return idea


def skeptic(idea: Idea, deps: Deps, st: Settings) -> list[dict[str, Any]]:
    """Objections with evidence. The strongest: an existing product doing the same thing."""
    objections = []
    sims = deps.similar(idea.pitch, k=3)
    if sims and sims[0]["similarity"] >= st.min_sim:
        top = sims[0]
        objections.append(
            {
                "dimension": "competition",
                "text": f"{top['name']} already offers this: {top.get('one_liner', '')}",
                "evidence_ids": [f"{top['card_id']}#c0"],
                "similarity": top["similarity"],
                "defeats": top["similarity"] >= st.defeat_sim,
            }
        )
    if not idea.gap_evidence_ids:
        objections.append(
            {
                "dimension": "demand_pain",
                "text": "No complaint or missing feature supports this idea.",
                "evidence_ids": [],
                "defeats": True,
            }
        )
    return objections


def revise(idea: Idea, objection: dict[str, Any], profile: dict[str, Any]) -> Idea:
    """Answer an accepted competition objection by narrowing to the student's segment."""
    seg = (profile.get("interests") or ["a specific niche"])[0]
    idea.revisions.append(f"Narrowed to {seg} after: {objection['text'][:120]}")
    idea.pitch = (
        f"{idea.pitch.rstrip('.')} — focused on {seg}, which {objection['text'].split(' already')[0]} does not target."
    )
    return idea


def run_debate(
    req: DiscoverRequest, deps: Deps, model: ChatModel | None = None, st: Settings | None = None
) -> DiscoverResult:
    st = st or Settings()
    log: list[dict[str, Any]] = []
    p = req.profile
    niches = deps.match_niches(p.get("interests", []), p.get("skills", []), req.wish, 3)
    log.append(
        {"agent": "niche_analyst", "kind": "tool_call", "tool": "analyst/match", "output": [n["id"] for n in niches]}
    )
    gaps_by_niche = {n["id"]: deps.gaps(n["id"], 8) for n in niches}
    log.append(
        {
            "agent": "gap_analyst",
            "kind": "tool_call",
            "tool": "analyst/gaps",
            "output": {k: len(v) for k, v in gaps_by_niche.items()},
        }
    )

    ideas: list[Idea] = []
    if model is not None:
        try:
            ideas = ideator_llm(model, niches, gaps_by_niche, p, req.n_ideas + 2)
            log.append({"agent": "ideator", "kind": "llm_call", "model": model.name, "output": len(ideas)})
        except LLMError as exc:
            log.append({"agent": "ideator", "kind": "llm_call", "error": str(exc)})
    if not ideas:
        ideas = ideator_offline(niches, gaps_by_niche, p, req.n_ideas + 2)
        log.append({"agent": "ideator", "kind": "decision", "tool": "template", "output": len(ideas)})

    dropped: list[dict[str, Any]] = []
    rounds = 0
    alive = [gap_analyst(i, deps, st) for i in ideas]
    for rnd in range(1, req.max_rounds + 1):
        rounds = rnd
        next_alive: list[Idea] = []
        changed = False
        for idea in alive:
            objs = skeptic(idea, deps, st)
            checks = (
                deps.check(
                    [{"id": str(k), "text": o["text"], "evidence_ids": o["evidence_ids"]} for k, o in enumerate(objs)]
                )
                if objs
                else []
            )
            accepted = [o for o, c in zip(objs, checks, strict=False) if c.get("supported")] + [
                o for o in objs if not o["evidence_ids"] and o.get("defeats")
            ]
            log.append(
                {
                    "agent": "skeptic",
                    "kind": "decision",
                    "round": rnd,
                    "idea": idea.title,
                    "objections": len(objs),
                    "accepted": len(accepted),
                }
            )
            idea.objections.extend({**o, "round": rnd, "accepted": o in accepted} for o in objs)
            fatal = [o for o in accepted if o.get("defeats")]
            if fatal:
                dropped.append(
                    {
                        "title": idea.title,
                        "round": rnd,
                        "reason": fatal[0]["text"],
                        "evidence_ids": fatal[0]["evidence_ids"],
                    }
                )
                changed = True
                continue
            if accepted and rnd < req.max_rounds:
                idea = revise(idea, accepted[0], p)
                changed = True
            idea.rounds_survived = rnd
            next_alive.append(idea)
        alive = next_alive
        if not changed:
            break
    return DiscoverResult(
        ideas=alive[: req.n_ideas],
        dropped=dropped,
        niches=niches,
        rounds=rounds,
        log=log,
        prompts={k: prompt_ref(k) for k in ("ideator", "gap_analyst", "skeptic")},
    )


class ChallengeRequest(BaseModel):
    idea: str
    dimension: str
    claim: str = ""
    claim_evidence_ids: list[str] = Field(default_factory=list)


def challenge_objections(
    req: ChallengeRequest, deps: Deps, model: ChatModel | None, st: Settings | None = None
) -> list[dict[str, Any]]:
    """Skeptic argues the opposite of one claim (U8). Returns objections; the critic decides which count."""
    st = st or Settings()
    hits = [h for h in deps.search(f"{req.idea} {req.claim}", k=6) if is_relevant(h, st.min_sim)]
    if model is not None and hits:
        ev = "\n".join(f"[{h['evidence_id']}] {sanitize(h['quote']).text[:300]}" for h in hits)
        try:
            r, _ = chat_json(
                model,
                prompt("skeptic"),
                f"IDEA: {req.idea}\nCLAIM ({req.dimension}): {req.claim}\nEVIDENCE:\n{fence(ev)}",
                SkepticReply,
                max_tokens=500,
            )
            valid = {h["evidence_id"] for h in hits}
            return [
                {**o, "dimension": req.dimension, "evidence_ids": [e for e in o.get("evidence_ids", []) if e in valid]}
                for o in r.objections[:3]
            ]
        except LLMError:
            pass
    out = []
    if req.dimension in ("competition", "differentiation"):
        sims = deps.similar(req.idea, k=2)
        if sims and sims[0]["similarity"] >= st.min_sim:
            out.append(
                {
                    "dimension": req.dimension,
                    "text": f"{sims[0]['name']} already covers this: {sims[0].get('one_liner', '')}",
                    "evidence_ids": [f"{sims[0]['card_id']}#c0"],
                }
            )
    elif hits:
        h = hits[0]
        out.append(
            {
                "dimension": req.dimension,
                "text": f"The evidence does not show this strongly: {h['quote'][:160]}",
                "evidence_ids": [h["evidence_id"]],
            }
        )
    return out
