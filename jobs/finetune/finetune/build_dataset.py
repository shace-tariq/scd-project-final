"""Build the M10 fine-tuning dataset (Guide Section 6.1).

python -m finetune.build_dataset --ideas 64 --out data/finetune/drafts.jsonl

1. Make study ideas from knowledge-base cards (never from eval/verdicts/labelled.yaml).
2. Run the real M9 validators in-process against the snapshot (M6 KB + M7 analyst loaded from KB_SNAPSHOT),
   capturing every request they send to the scorer: these are exactly the inputs M10 sees in production.
3. Draft a label for each (idea, evidence, dimension) with a hosted "teacher" model using the scorer prompt and
   rubric (LLM_BASE_URL / LLM_MODEL / LLM_API_KEY). Without a key, the feature rule drafts it (label_source=rules).
4. Write one row per example with idea_id, the exact system/user prompts, the draft and checked=false.
   Then: python -m finetune.check (hand-check >= 60 test examples) and python -m finetune.split.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
PROFILES = [
    {
        "skills": ["python", "javascript", "react"],
        "hours_per_week": 12,
        "weeks_available": 12,
        "team_size": 2,
        "compute": "laptop",
        "goal": "portfolio",
        "interests": ["developer tools"],
    },
    {
        "skills": ["python", "pytorch"],
        "hours_per_week": 10,
        "weeks_available": 10,
        "team_size": 1,
        "compute": "free_gpu",
        "goal": "course_project",
        "interests": ["machine learning"],
    },
    {
        "skills": ["javascript", "node"],
        "hours_per_week": 20,
        "weeks_available": 20,
        "team_size": 2,
        "compute": "paid",
        "goal": "startup",
        "interests": ["web"],
    },
    {
        "skills": ["python"],
        "hours_per_week": 5,
        "weeks_available": 8,
        "team_size": 1,
        "compute": "laptop",
        "goal": "course_project",
        "interests": ["productivity"],
    },
]
TEMPLATES = [
    "{what}, built for {who}.",
    "A simpler alternative to {name} for {who}: {what_short}.",
    "For {who}: {what_short}.",
    "A small open source project for {who}. {what}.",
]


def _clean(s: str) -> str:
    s = re.sub(r"^(show hn|ask hn|launch hn|tell hn)\s*:\s*", "", s.strip(), flags=re.I)
    s = re.sub(r"\s+", " ", s)
    return s.rstrip(" .")


def make_ideas(cards: list[dict[str, Any]], n: int, seed: int) -> list[dict[str, Any]]:
    """Ideas inspired by cards, with varied wording and profiles so all score levels appear."""
    rng = random.Random(seed)
    pool = [c for c in cards if len(_clean(c.get("summary") or c["name"])) > 25]
    rng.shuffle(pool)
    ideas = []
    for c in pool[:n]:
        what = _clean(c.get("summary") or c["name"])
        what_l = what[0].lower() + what[1:]
        who = rng.choice(["students", "small dev teams", "open source maintainers", "freelancers", "researchers"])
        t = rng.choice(TEMPLATES)
        text = t.format(who=who, what=what, what_short=what_l[:120], name=_clean(c["name"]).split(":")[0][:60])
        iid = "ft_" + hashlib.sha1(text.encode()).hexdigest()[:10]
        ideas.append({"idea_id": iid, "idea": text, "profile": rng.choice(PROFILES), "inspired_by": c["id"]})
    return ideas


class _Local:
    """ServiceClient look-alike over an in-process FastAPI app."""

    def __init__(self, app: Any) -> None:
        from fastapi.testclient import TestClient

        self.c = TestClient(app)

    def get(self, path: str, **kw: Any) -> Any:
        r = self.c.get(path, **kw)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, body: Any, **kw: Any) -> Any:
        r = self.c.post(path, json=body, **kw)
        r.raise_for_status()
        return r.json()


def capture_requests(ideas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run the four validators per idea and keep every scorer request they make."""
    from analyst_service import main as analyst_main
    from kb_service import main as kb_main
    from scorer_service.scoring import Scorer
    from validators_service.main import HttpDeps
    from validators_service.scorers import REGISTRY, ScorerRequest, Settings

    analyst_main.recompute()
    captured: list[dict[str, Any]] = []
    rules = Scorer()

    class Deps(HttpDeps):
        def __init__(self) -> None:
            self.kb = _Local(kb_main.app)  # type: ignore[assignment]
            self.analyst = _Local(analyst_main.app)  # type: ignore[assignment]

        def score(
            self,
            dimension: Any,
            idea: str,
            profile: dict[str, Any],
            evidence: list[dict[str, Any]],
            features: dict[str, float],
        ) -> dict[str, Any]:
            from scorer_service.scoring import ScoreRequest

            req = ScoreRequest.model_validate(
                {
                    "dimension": dimension.value if hasattr(dimension, "value") else dimension,
                    "idea": idea,
                    "profile": profile,
                    "features": features,
                    "evidence": [
                        {"evidence_id": e["evidence_id"], "quote": e["quote"], "source": e["source"]} for e in evidence
                    ],
                }
            )
            captured.append({"_req": req, "_idea_id": current["idea_id"]})
            return rules.score(req).model_dump(mode="json")

    deps, st = Deps(), Settings()
    current: dict[str, Any] = {}
    for i, idea in enumerate(ideas):
        current.update(idea)
        for name in ("demand", "competition", "feasibility", "risk"):
            REGISTRY[name](ScorerRequest(idea=idea["idea"], profile=idea["profile"]), deps, st)
        print(f"  captured {i + 1}/{len(ideas)} ideas, {len(captured)} scorer requests", file=sys.stderr)
    return captured


def draft_labels(captured: list[dict[str, Any]], ideas: list[dict[str, Any]], pause_s: float) -> list[dict[str, Any]]:
    from idea_common.feature_rules import rule_score
    from idea_common.llm import LLMError, hosted_from_env
    from scorer_service.scoring import Scorer, build_user_prompt, system_prompt

    teacher = hosted_from_env()
    by_id = {i["idea_id"]: i for i in ideas}
    rows = []
    checker = Scorer(hosted=teacher) if teacher else None
    for n, cap in enumerate(captured):
        req = cap["_req"]
        row: dict[str, Any] = {
            "example_id": f"{cap['_idea_id']}:{req.dimension.value}",
            "idea_id": cap["_idea_id"],
            "dimension": req.dimension.value,
            "idea": req.idea,
            "inspired_by": by_id[cap["_idea_id"]]["inspired_by"],
            "evidence_ids": [e.evidence_id for e in req.evidence],
            "system": system_prompt(req.dimension),
            "user": build_user_prompt(req),
            "checked": False,
            "human": None,
        }
        draft = None
        if checker is not None and req.evidence:
            try:
                reply, usage = checker._model_score(teacher, req)  # type: ignore[arg-type]
                draft = reply.model_dump()
                row["label_source"] = f"teacher:{teacher.name}"  # type: ignore[union-attr]
                row["teacher_cost_usd"] = usage.cost_usd
            except LLMError as exc:
                row["teacher_error"] = str(exc)[:200]
            time.sleep(pause_s)
        if draft is None:
            if not req.evidence:
                draft = {"score": 0.0, "confidence": 0.0, "evidence_ids": [], "reason": "No evidence.", "abstain": True}
            else:
                s, conf, why = rule_score(req.dimension, req.features)
                ids = [e.evidence_id for e in req.evidence[:2]]
                draft = {
                    "score": s,
                    "confidence": conf,
                    "evidence_ids": ids,
                    "reason": f"{why} [{', '.join(ids)}]",
                    "abstain": False,
                }
            row["label_source"] = "rules"
        row["draft"] = draft
        rows.append(row)
        if n % 20 == 0:
            print(f"  labelled {n + 1}/{len(captured)}", file=sys.stderr)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ideas", type=int, default=64)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--snapshot", default=str(ROOT / "data/snapshot/cards.jsonl"))
    ap.add_argument("--out", type=Path, default=ROOT / "data/finetune/drafts.jsonl")
    ap.add_argument(
        "--pause",
        type=float,
        default=float(os.environ.get("TEACHER_PAUSE_S", "2.2")),
        help="seconds between teacher calls (free-tier rate limits)",
    )
    args = ap.parse_args(argv)
    os.environ.setdefault("KB_SNAPSHOT", args.snapshot)
    os.environ.pop("DATABASE_URL", None)
    cards = [json.loads(line) for line in Path(args.snapshot).read_text().splitlines() if line.strip()]
    ideas = make_ideas(cards, args.ideas, args.seed)
    captured = capture_requests(ideas)
    rows = draft_labels(captured, ideas, args.pause)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    dims: dict[str, int] = {}
    levels: dict[str, int] = {}
    for r in rows:
        dims[r["dimension"]] = dims.get(r["dimension"], 0) + 1
        lvl = "abstain" if r["draft"].get("abstain") else str(round(float(r["draft"]["score"])))
        levels[lvl] = levels.get(lvl, 0) + 1
    print(
        json.dumps(
            {
                "examples": len(rows),
                "ideas": len(ideas),
                "by_dimension": dims,
                "by_level": levels,
                "label_sources": sorted({r["label_source"] for r in rows}),
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
