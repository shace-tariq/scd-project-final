"""Hand-check the draft labels of test ideas (Guide 6.1.2). Interactive; saves after every answer.

python -m finetune.check --who "Member 1"

For each unchecked example of a test idea it shows the idea, the evidence and the draft label.
Enter = accept the draft, a number (0-5, halves allowed) = your score, a = abstain, s = skip, q = quit.
You can add evidence ids after the score, e.g. "3.5 card_ab12#c0 card_77f1#c1".
"""

from __future__ import annotations

import argparse
import json
import textwrap
from pathlib import Path

from .split import D, load


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--drafts", type=Path, default=D / "drafts.jsonl")
    ap.add_argument("--who", required=True, help="name of the person checking")
    ap.add_argument("--target", type=int, default=60)
    args = ap.parse_args(argv)
    split = json.loads((D / "split.json").read_text())
    rows = load(args.drafts)

    def save() -> None:
        args.drafts.write_text("".join(json.dumps(r) + "\n" for r in rows))

    todo = [r for r in rows if split.get(r["idea_id"]) == "test" and not r.get("checked")]
    done = sum(1 for r in rows if split.get(r["idea_id"]) == "test" and r.get("checked"))
    for r in todo:
        if done >= args.target:
            print(f"{done} examples checked, target reached.")
            break
        print("\n" + "=" * 100)
        print(f"[{done + 1}/{args.target}] {r['example_id']}   dimension: {r['dimension']}")
        print(textwrap.fill("IDEA: " + r["idea"], 100))
        print(r["user"].split("EVIDENCE:", 1)[1][:1800])
        print("DRAFT:", json.dumps(r["draft"]))
        ans = input("Enter=accept | score [ids...] | a=abstain | s=skip | q=quit > ").strip()
        if ans == "q":
            break
        if ans == "s":
            continue
        if ans == "":
            human = dict(r["draft"])
        elif ans == "a":
            human = {
                "score": 0.0,
                "confidence": 0.0,
                "evidence_ids": [],
                "reason": "No evidence supports a score.",
                "abstain": True,
            }
        else:
            parts = ans.split()
            try:
                score = float(parts[0])
                assert 0 <= score <= 5
            except (ValueError, AssertionError):
                print("not a score between 0 and 5, skipped")
                continue
            ids = parts[1:] or r["draft"].get("evidence_ids", [])
            ids = [i for i in ids if i in r["evidence_ids"]]
            reason = input("one-line reason (Enter keeps the draft reason) > ").strip() or r["draft"].get("reason", "")
            human = {
                "score": score,
                "confidence": r["draft"].get("confidence", 0.7),
                "evidence_ids": ids,
                "reason": reason,
                "abstain": False,
            }
        r["human"], r["checked"], r["checked_by"] = human, True, args.who
        r["changed"] = human != r["draft"]
        done += 1
        save()
    changed = sum(1 for r in rows if r.get("checked") and r.get("changed"))
    print(f"\nchecked: {done} test examples ({changed} changed from the draft). Next: python -m finetune.split --write")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
