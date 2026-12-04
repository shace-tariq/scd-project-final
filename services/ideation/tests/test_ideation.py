"""M8 tests: ideas cite gaps, Skeptic defeats copies with evidence, rounds are capped, LLM ideas must cite real gaps."""

from __future__ import annotations

import json
from typing import Any

from idea_common.llm import RecordedLLM
from ideation_service.debate import ChallengeRequest, DiscoverRequest, Settings, challenge_objections, run_debate

NICHES = [{"id": "niche_01", "name": "notes / study", "status": "rising", "keywords": ["notes", "study"]}]
GAPS = [
    {
        "text": "I wish there was a way to turn lecture slides into flashcards",
        "evidence_id": "card_g1#c0",
        "card_id": "card_g1",
        "card": "G1",
        "url": "u",
    },
    {
        "text": "Is there a tool that syncs Anki decks with Notion?",
        "evidence_id": "card_g2#c0",
        "card_id": "card_g2",
        "card": "G2",
        "url": "u",
    },
]


class FakeDeps:
    def __init__(self, sim: float = 0.6, supported: bool = True) -> None:
        self.sim = sim
        self.supported = supported
        self.checked = 0

    def match_niches(self, interests: list[str], skills: list[str], wish: str, limit: int) -> list[dict[str, Any]]:
        return NICHES

    def gaps(self, niche_id: str, limit: int) -> list[dict[str, Any]]:
        return GAPS

    def search(self, query: str, k: int, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        return [
            {
                "evidence_id": "card_p#c0",
                "card_id": "card_p",
                "quote": "frustrated making flashcards by hand",
                "similarity": 0.7,
            }
        ]

    def similar(self, text: str, k: int) -> list[dict[str, Any]]:
        return [
            {
                "card_id": "card_anki",
                "name": "Anki",
                "one_liner": "spaced repetition flashcards",
                "similarity": self.sim,
            }
        ]

    def check(self, claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.checked += len(claims)
        return [{"id": c["id"], "supported": self.supported and bool(c["evidence_ids"])} for c in claims]


PROFILE = {"interests": ["medical students"], "skills": ["python"]}


def test_every_idea_cites_gap_evidence() -> None:
    res = run_debate(DiscoverRequest(profile=PROFILE, n_ideas=2), FakeDeps())
    assert res.ideas and all(i.gap_evidence_ids for i in res.ideas)
    assert all(e.startswith("card_") for i in res.ideas for e in i.gap_evidence_ids)


def test_skeptic_defeats_copy_with_evidence() -> None:
    res = run_debate(DiscoverRequest(profile=PROFILE, n_ideas=2), FakeDeps(sim=0.95))
    assert not res.ideas
    assert res.dropped and res.dropped[0]["evidence_ids"] == ["card_anki#c0"]


def test_unsupported_objection_is_ignored() -> None:
    res = run_debate(DiscoverRequest(profile=PROFILE, n_ideas=2), FakeDeps(sim=0.95, supported=False))
    assert res.ideas and not res.dropped


def test_rounds_are_capped_and_ideas_revised() -> None:
    res = run_debate(DiscoverRequest(profile=PROFILE, n_ideas=1, max_rounds=3), FakeDeps(sim=0.7))
    assert res.rounds <= 3
    assert res.ideas[0].revisions and "medical students" in res.ideas[0].pitch


def test_llm_ideas_without_real_gap_ids_are_rejected() -> None:
    reply = json.dumps(
        {
            "ideas": [
                {"title": "Fake", "pitch": "x", "gap_evidence_ids": ["card_made_up#c0"]},
                {
                    "title": "Slides to cards",
                    "pitch": "turn slides into flashcards",
                    "gap_evidence_ids": ["card_g1#c0"],
                },
            ]
        }
    )
    res = run_debate(
        DiscoverRequest(profile=PROFILE, n_ideas=3), FakeDeps(), model=RecordedLLM(default=reply), st=Settings()
    )
    assert [i.title for i in res.ideas] == ["Slides to cards"]


def test_challenge_returns_evidence_backed_objection() -> None:
    objs = challenge_objections(
        ChallengeRequest(idea="flashcards from slides", dimension="competition", claim="few competitors"),
        FakeDeps(sim=0.8),
        None,
    )
    assert objs and objs[0]["evidence_ids"] == ["card_anki#c0"]
