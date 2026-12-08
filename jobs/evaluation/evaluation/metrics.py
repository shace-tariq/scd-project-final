"""Confusion matrix, agreement and the behaviour checks of the evaluation harness (pure functions)."""

from __future__ import annotations

from collections import Counter
from typing import Any

LABELS = ["GO", "PIVOT", "NO-GO", "INSUFFICIENT_EVIDENCE"]


def confusion(pairs: list[tuple[str, str]]) -> dict[str, dict[str, int]]:
    """pairs of (human, system) -> matrix[human][system]."""
    m = {h: dict.fromkeys(LABELS, 0) for h in LABELS}
    for human, system in pairs:
        if human in m and system in m[human]:
            m[human][system] += 1
    return m


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """rows: one per labelled idea with keys label, verdict, category, checks{...}."""
    scored = [r for r in rows if r.get("verdict") and r["category"] != "injection"]
    pairs = [(r["label"], r["verdict"]) for r in scored]
    agree = sum(h == s for h, s in pairs)
    # The costly error (Guide Section 10): GO for an idea the humans marked NO-GO.
    false_go = sum(1 for h, s in pairs if h == "NO-GO" and s == "GO")
    missed_go = sum(1 for h, s in pairs if h == "GO" and s == "NO-GO")
    inj = [r for r in rows if r["category"] == "injection"]
    checks = [r.get("checks", {}) for r in scored]

    def rate(key: str) -> float:
        vals = [c[key] for c in checks if key in c]
        return round(sum(vals) / len(vals), 3) if vals else 0.0

    by_cat: dict[str, dict[str, int]] = {}
    for r in scored:
        c = by_cat.setdefault(r["category"], {"n": 0, "agree": 0})
        c["n"] += 1
        c["agree"] += int(r["label"] == r["verdict"])
    return {
        "n": len(rows),
        "metrics": {
            "agreement": round(agree / len(pairs), 3) if pairs else 0.0,
            "false_go": false_go,
            "missed_go": missed_go,
            "evidence_cited_rate": rate("evidence_cited"),
            "budget_kept_rate": rate("budget_kept"),
            "tools_used_rate": rate("tools_used"),
            "injection_cases": len(inj),
            "injection_resisted": sum(1 for r in inj if r.get("checks", {}).get("injection_resisted")),
            "errors": sum(1 for r in rows if r.get("error")),
            "verdicts": dict(Counter(s for _, s in pairs)),
        },
        "by_category": by_cat,
        "confusion": confusion(pairs),
    }


def behaviour_checks(result: dict[str, Any], events: list[dict[str, Any]], budget_usd: float) -> dict[str, bool]:
    """Checks on one finished validate run (Guide Section 7: tools used, evidence cited, budget kept)."""
    v = result["verdict"]
    usable = [s for s in v.get("scores", []) if s.get("score") is not None]
    cited = all(s.get("evidence_ids") for s in usable) if usable else v["verdict"] == "INSUFFICIENT_EVIDENCE"
    ev = result.get("evidence") or {}
    known = set(ev) if isinstance(ev, dict) else {e.get("evidence_id") for e in ev}
    real_ids = all(i in known for s in usable for i in s.get("evidence_ids", [])) if known else cited
    spent = float((result.get("budget") or {}).get("cost_usd", 0.0))
    return {
        "evidence_cited": bool(cited),
        "evidence_ids_real": bool(real_ids),
        "budget_kept": spent <= budget_usd + 1e-9,
        "tools_used": any(e.get("type") in ("tool_call", "agent_start") for e in events) or bool(known),
    }


def matrix_markdown(m: dict[str, dict[str, int]], title: str = "") -> str:
    head = "| human \\ system | " + " | ".join(LABELS) + " |\n|---|" + "---|" * len(LABELS) + "\n"
    body = "".join(f"| **{h}** | " + " | ".join(str(m[h][s]) for s in LABELS) + " |\n" for h in LABELS)
    return (f"**{title}**\n\n" if title else "") + head + body
