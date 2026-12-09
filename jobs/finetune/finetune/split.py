"""Split the dataset by idea (Guide 6.1.3) and write chat-format JSONL for training and evaluation.

python -m finetune.split            # 1st time: assigns ideas to train/test (80/20) in data/finetune/split.json
python -m finetune.split --write    # after hand-checking: writes train.jsonl and test.jsonl

train.jsonl: all examples of train ideas (human label if checked, else the teacher draft).
test.jsonl:  hand-checked examples of test ideas only, with the human label. These are the evaluation set.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
D = ROOT / "data/finetune"


def load(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def assign(rows: list[dict[str, Any]], test_share: float, seed: int) -> dict[str, str]:
    ideas = sorted({r["idea_id"] for r in rows})
    random.Random(seed).shuffle(ideas)
    n_test = max(1, round(len(ideas) * test_share))
    return {i: ("test" if k < n_test else "train") for k, i in enumerate(ideas)}


def label(r: dict[str, Any]) -> dict[str, Any]:
    lab = r["human"] if r.get("checked") and r.get("human") else r["draft"]
    return {k: lab[k] for k in ("score", "confidence", "evidence_ids", "reason", "abstain") if k in lab}


def chat(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "messages": [
            {"role": "system", "content": r["system"]},
            {"role": "user", "content": r["user"]},
            {"role": "assistant", "content": json.dumps(label(r))},
        ],
        "example_id": r["example_id"],
        "idea_id": r["idea_id"],
        "dimension": r["dimension"],
        "checked": bool(r.get("checked")),
        "evidence_ids": r["evidence_ids"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--drafts", type=Path, default=D / "drafts.jsonl")
    ap.add_argument("--test-share", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    rows = load(args.drafts)
    split_file = D / "split.json"
    if split_file.exists():
        split = json.loads(split_file.read_text())
    else:
        split = assign(rows, args.test_share, args.seed)
        split_file.write_text(json.dumps(split, indent=1, sort_keys=True))
    train = [r for r in rows if split.get(r["idea_id"]) == "train"]
    test_all = [r for r in rows if split.get(r["idea_id"]) == "test"]
    test = [r for r in test_all if r.get("checked")]
    overlap = {r["idea_id"] for r in train} & {r["idea_id"] for r in test_all}
    assert not overlap, f"ideas in both splits: {overlap}"
    print(
        f"train ideas {len({r['idea_id'] for r in train})}, examples {len(train)}; "
        f"test ideas {len({r['idea_id'] for r in test_all})}, examples {len(test_all)}, hand-checked {len(test)}"
    )
    if args.write:
        if len(test) < 60:
            print(
                f"only {len(test)} test examples are hand-checked; the guide asks for at least 60 (python -m finetune.check)"
            )
        for name, part in (("train", train), ("test", test)):
            with (D / f"{name}.jsonl").open("w") as f:
                for r in part:
                    f.write(json.dumps(chat(r)) + "\n")
        print(f"wrote {D / 'train.jsonl'} and {D / 'test.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
