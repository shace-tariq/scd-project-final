"""Tune T_go, T_no and the floor offline (Guide Section 10) by replaying stored verdict requests through M11.

python -m evaluation.tune results.json [--write-report docs/eval/tuning.md]

No model or tool calls: each labelled idea's recorded scores and gate inputs are re-evaluated with every
candidate setting. The objective counts agreement, charges a GO on a human NO-GO three times, and prefers
settings close to the current ones, so the values are not fitted tightly to a small labelled set.
"""

from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path
from typing import Any

from verdict_engine.config import VerdictConfig, load_config
from verdict_engine.engine import VerdictRequest, evaluate

from .metrics import confusion, matrix_markdown

FALSE_GO_COST = 3.0
DISTANCE_COST = 0.02  # per threshold point moved: a tie-breaker, not a driver


def replay(rows: list[dict[str, Any]], cfg: VerdictConfig) -> list[tuple[str, str]]:
    pairs = []
    for r in rows:
        req = VerdictRequest.model_validate(r["verdict_request"])
        pairs.append((r["label"], evaluate(req, cfg).verdict.value))
    return pairs


def score(pairs: list[tuple[str, str]], cfg: VerdictConfig, base: VerdictConfig) -> tuple[float, int, int]:
    agree = sum(h == s for h, s in pairs)
    false_go = sum(1 for h, s in pairs if h == "NO-GO" and s == "GO")
    moved = abs(cfg.thresholds.T_go - base.thresholds.T_go) + abs(cfg.thresholds.T_no - base.thresholds.T_no)
    moved += 10 * abs(cfg.thresholds.floor - base.thresholds.floor)
    return agree - FALSE_GO_COST * false_go - DISTANCE_COST * moved, agree, false_go


def with_thresholds(base: VerdictConfig, t_go: float, t_no: float, floor: float) -> VerdictConfig:
    th = base.thresholds.model_copy(update={"T_go": t_go, "T_no": t_no, "floor": floor})
    return base.model_copy(update={"thresholds": th})


def tune(rows: list[dict[str, Any]], base: VerdictConfig) -> dict[str, Any]:
    usable = [r for r in rows if r.get("verdict_request") and r["category"] != "injection"]
    before = replay(usable, base)
    best = (score(before, base, base), base)
    for t_go, t_no, floor in itertools.product(
        [x / 2 for x in range(120, 171, 5)],  # 60.0 .. 85.0
        [x / 2 for x in range(70, 121, 5)],  # 35.0 .. 60.0
        [1.0, 1.5, 2.0],
    ):
        if t_no >= t_go - 5:
            continue
        cfg = with_thresholds(base, t_go, t_no, floor)
        s = score(replay(usable, cfg), cfg, base)
        if s[0] > best[0][0]:
            best = (s, cfg)
    after = replay(usable, best[1])
    n = len(usable) or 1
    return {
        "n": len(usable),
        "before": {
            "thresholds": base.thresholds.model_dump(),
            "agreement": round(sum(h == s for h, s in before) / n, 3),
            "false_go": sum(1 for h, s in before if h == "NO-GO" and s == "GO"),
            "confusion": confusion(before),
        },
        "after": {
            "thresholds": best[1].thresholds.model_dump(),
            "agreement": round(sum(h == s for h, s in after) / n, 3),
            "false_go": sum(1 for h, s in after if h == "NO-GO" and s == "GO"),
            "confusion": confusion(after),
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    ap.add_argument("--write-report", type=Path, default=None)
    args = ap.parse_args(argv)
    rows = json.loads(args.results.read_text())["rows"]
    out = tune(rows, load_config())
    b, a = out["before"], out["after"]
    md = (
        f"# Verdict tuning ({out['n']} labelled ideas with a stored verdict request)\n\n"
        f"Before: T_go {b['thresholds']['T_go']}, T_no {b['thresholds']['T_no']}, floor {b['thresholds']['floor']}"
        f" -> agreement {b['agreement']:.0%}, false GO {b['false_go']}\n\n"
        f"After: T_go {a['thresholds']['T_go']}, T_no {a['thresholds']['T_no']}, floor {a['thresholds']['floor']}"
        f" -> agreement {a['agreement']:.0%}, false GO {a['false_go']}\n\n"
        + matrix_markdown(b["confusion"], "Before")
        + "\n"
        + matrix_markdown(a["confusion"], "After")
        + "\nCopy the 'after' thresholds into config/verdict.yaml, bump config_version, run "
        "scripts/gen_configmaps.py and re-run the evaluation.\n"
    )
    print(md)
    if args.write_report:
        args.write_report.parent.mkdir(parents=True, exist_ok=True)
        args.write_report.write_text(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
