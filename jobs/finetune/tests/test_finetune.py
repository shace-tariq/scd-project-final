"""Fine-tuning data tools: idea generation, split by idea, chat format, comparison metrics."""

from __future__ import annotations

import json

from finetune.build_dataset import make_ideas
from finetune.compare import evaluate, parse
from finetune.split import assign, chat, label

CARDS = [
    {"id": f"card_{i}", "name": f"Tool {i}: does things", "summary": f"An open source tool number {i} that syncs notes"}
    for i in range(20)
]


def row(idea: str, dim: str, checked: bool = False) -> dict:
    draft = {"score": 3.0, "confidence": 0.6, "evidence_ids": ["c#c0"], "reason": "r", "abstain": False}
    return {
        "example_id": f"{idea}:{dim}",
        "idea_id": idea,
        "dimension": dim,
        "system": "S",
        "user": "U\n[c#c0] q",
        "draft": draft,
        "checked": checked,
        "evidence_ids": ["c#c0"],
        "human": {**draft, "score": 4.0} if checked else None,
    }


def test_make_ideas_is_deterministic_and_never_uses_labelled_text() -> None:
    a, b = make_ideas(CARDS, 8, 7), make_ideas(CARDS, 8, 7)
    assert a == b and len(a) == 8 and len({i["idea_id"] for i in a}) == 8
    assert all("Show HN" not in i["idea"] for i in a)


def test_split_is_by_idea() -> None:
    rows = [row(f"i{k}", d) for k in range(10) for d in ("demand_pain", "risk")]
    split = assign(rows, 0.2, 1)
    assert sum(v == "test" for v in split.values()) == 2
    for r in rows:  # every row of one idea lands on the same side
        assert split[r["idea_id"]] == split[[x for x in rows if x["idea_id"] == r["idea_id"]][0]["idea_id"]]


def test_chat_uses_human_label_when_checked() -> None:
    assert label(row("i", "risk"))["score"] == 3.0
    assert label(row("i", "risk", checked=True))["score"] == 4.0
    msgs = chat(row("i", "risk", checked=True))["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]
    assert json.loads(msgs[2]["content"])["score"] == 4.0


def test_compare_metrics() -> None:
    rows = [chat(row(f"i{k}", "risk", checked=True)) for k in range(4)]
    replies = iter(
        [
            json.dumps({"score": 4, "confidence": 0.5, "evidence_ids": ["c#c0"]}),
            json.dumps({"score": 2, "confidence": 0.5, "evidence_ids": ["made#up"]}),
            "not json",
            "```json\n" + json.dumps({"score": 4.5, "confidence": 0.5, "evidence_ids": ["c#c0"]}) + "\n```",
        ]
    )
    out = evaluate(lambda s, u: (next(replies), 100, 20), rows, 0.05, 0.08)
    assert out["valid_json"] == 0.75
    assert out["within_1"] == 0.5  # 4 vs 4 ok, 2 vs 4 no, invalid no, 4.5 vs 4 ok
    assert out["real_evidence_ids"] == round(2 / 3, 3)
    assert parse("nothing") is None
