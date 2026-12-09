"""Compare base, fine-tuned and hosted models on the hand-checked test set (Guide 6.3).

python -m finetune.compare --test data/finetune/test.jsonl \
    --backend base=openai:http://localhost:8081/v1@base \
    --backend finetuned=openai:http://localhost:8082/v1@scorer-lora \
    --backend hosted=openai:https://api.groq.com/openai/v1@openai/gpt-oss-120b#LLM_API_KEY \
    --out docs/eval/finetune-comparison.md

Backend spec: name=openai:<base_url>@<model>[#ENV_VAR_WITH_KEY] or name=hf:<local model dir> (Kaggle GPU).
Reports one table: MAE and share within 1 point vs. the human score, valid-JSON rate, share of real
evidence ids, mean latency and cost per score; plus the worst cases for the fine-tuned model.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

Generate = Callable[[str, str], tuple[str, int, int]]  # (system, user) -> (text, tokens_in, tokens_out)


class Reply(BaseModel):
    score: float = Field(ge=0, le=5)
    confidence: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list)
    reason: str = ""
    abstain: bool = False


def openai_backend(spec: str) -> Generate:
    import httpx

    url_model, _, key_env = spec.partition("#")
    url, _, model = url_model.rpartition("@")
    key = os.environ.get(key_env, "") if key_env else ""

    def gen(system: str, user: str) -> tuple[str, int, int]:
        h = {"authorization": f"Bearer {key}"} if key else {}
        body = {
            "model": model,
            "temperature": 0,
            "max_tokens": 300,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        r = httpx.post(url.rstrip("/") + "/chat/completions", json=body, headers=h, timeout=120)
        r.raise_for_status()
        d = r.json()
        u = d.get("usage") or {}
        return (
            d["choices"][0]["message"]["content"] or "",
            int(u.get("prompt_tokens", 0)),
            int(u.get("completion_tokens", 0)),
        )

    return gen


def hf_backend(path: str) -> Generate:  # pragma: no cover - needs a GPU
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(path)
    try:  # transformers >= 4.56 calls it dtype; torch_dtype is deprecated/removed later
        model = AutoModelForCausalLM.from_pretrained(path, dtype=torch.float16, device_map="auto")
    except TypeError:
        model = AutoModelForCausalLM.from_pretrained(path, torch_dtype=torch.float16, device_map="auto")

    def gen(system: str, user: str) -> tuple[str, int, int]:
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        # return_dict=True gives the same shape on transformers 4.x and 5.x (5.x made it the default).
        enc = tok.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt", return_dict=True)
        ids = enc["input_ids"].to(model.device)
        mask = enc["attention_mask"].to(model.device)
        out = model.generate(input_ids=ids, attention_mask=mask, max_new_tokens=300, do_sample=False)
        text = tok.decode(out[0][ids.shape[1] :], skip_special_tokens=True)
        return text, int(ids.shape[1]), int(out.shape[1] - ids.shape[1])

    return gen


def parse(text: str) -> Reply | None:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`").removeprefix("json").strip()
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < 0:
        return None
    try:
        return Reply.model_validate(json.loads(t[start : end + 1]))
    except (json.JSONDecodeError, ValidationError):
        return None


def evaluate(gen: Generate, rows: list[dict[str, Any]], price_in: float, price_out: float) -> dict[str, Any]:
    errs, within, valid, real, lat, cost, cases = [], 0, 0, [], [], 0.0, []
    for r in rows:
        system, user, gold_s = (m["content"] for m in r["messages"])
        gold = json.loads(gold_s)
        allowed = set(r.get("evidence_ids") or []) or {
            line.split("]")[0][1:] for line in user.split("\n") if line.startswith("[")
        }
        t0 = time.perf_counter()
        try:
            text, tin, tout = gen(system, user)
        except Exception as exc:  # count as invalid, keep going
            text, tin, tout = f"ERROR {exc}", 0, 0
        lat.append((time.perf_counter() - t0) * 1000)
        cost += tin / 1e6 * price_in + tout / 1e6 * price_out
        rep = parse(text)
        if rep is None:
            cases.append({"example_id": r.get("example_id"), "gold": gold.get("score"), "got": None, "raw": text[:200]})
            continue
        valid += 1
        if rep.evidence_ids:
            real.append(sum(i in allowed for i in rep.evidence_ids) / len(rep.evidence_ids))
        g = 0.0 if gold.get("abstain") else float(gold["score"])
        p = 0.0 if rep.abstain else rep.score
        errs.append(abs(g - p))
        within += abs(g - p) <= 1.0
        cases.append(
            {
                "example_id": r.get("example_id"),
                "dimension": r.get("dimension"),
                "gold": g,
                "got": p,
                "reason": rep.reason[:160],
            }
        )
    n = len(rows) or 1
    return {
        "n": len(rows),
        "mae": round(statistics.mean(errs), 3) if errs else None,
        "within_1": round(within / n, 3),
        "valid_json": round(valid / n, 3),
        "real_evidence_ids": round(statistics.mean(real), 3) if real else 0.0,
        "latency_ms": round(statistics.mean(lat), 1) if lat else None,
        "cost_per_score_usd": round(cost / n, 6),
        "cases": cases,
    }


def table(results: dict[str, dict[str, Any]]) -> str:
    head = "| model | n | MAE | within 1 | valid JSON | real evidence ids | latency (ms) | cost / score |\n|---|---|---|---|---|---|---|---|\n"
    return head + "".join(
        f"| {k} | {v['n']} | {v['mae']} | {v['within_1']:.0%} | {v['valid_json']:.0%} | {v['real_evidence_ids']:.0%} "
        f"| {v['latency_ms']} | ${v['cost_per_score_usd']:.6f} |\n"
        for k, v in results.items()
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", type=Path, required=True)
    ap.add_argument("--backend", action="append", required=True)
    ap.add_argument("--price", action="append", default=[], help="name=in_per_1M,out_per_1M (e.g. hosted=0.05,0.08)")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--json", type=Path, default=None)
    ap.add_argument("--title", default="Scoring model comparison (hand-checked test set)")
    args = ap.parse_args(argv)
    rows = [json.loads(line) for line in args.test.read_text().splitlines() if line.strip()]
    prices = {p.split("=")[0]: tuple(float(x) for x in p.split("=")[1].split(",")) for p in args.price}
    results = {}
    for spec in args.backend:
        name, _, rest = spec.partition("=")
        kind, _, target = rest.partition(":")
        gen = openai_backend(target) if kind == "openai" else hf_backend(target)
        pin, pout = prices.get(name, (0.0, 0.0))
        results[name] = evaluate(gen, rows, pin, pout)
        print(f"{name}: {json.dumps({k: v for k, v in results[name].items() if k != 'cases'})}", flush=True)
    md = f"# {args.title}\n\n" + table(results)
    if "finetuned" in results:
        worst = sorted(
            (c for c in results["finetuned"]["cases"] if c.get("got") is not None),
            key=lambda c: -abs(c["gold"] - c["got"]),
        )[:5]
        md += "\n**Largest fine-tuned errors** (look here for the case where fine-tuning did not help):\n\n"
        md += "".join(
            f"- {c['example_id']} ({c.get('dimension')}): human {c['gold']}, model {c['got']} — {c.get('reason', '')}\n"
            for c in worst
        )
    print(md)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(md)
    if args.json:
        args.json.write_text(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
