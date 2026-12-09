"""QLoRA fine-tuning of the M10 scoring model on a free Kaggle/Colab GPU (T4 16 GB is enough).

In a Kaggle notebook with GPU on and internet on:
    !git clone https://github.com/shace-tariq/scd-project-final && cd scd-project-final
    !pip install -q unsloth pyyaml
    !python jobs/finetune/train_qlora.py --train data/finetune/train.jsonl --out /kaggle/working/scorer
Outputs: LoRA adapter, merged 16-bit model, GGUF q4_k_m file and training_log.json (loss curves).
Upload the .gguf as a GitHub release asset (never commit weights) and set MODEL_GGUF_URL for the model server.
"""

from __future__ import annotations

import argparse
import inspect
import json
import random
from pathlib import Path
from typing import Any

import yaml


def split_by_idea(rows: list[dict], share: float, seed: int) -> tuple[list[dict], list[dict]]:
    ideas = sorted({r["idea_id"] for r in rows})
    random.Random(seed).shuffle(ideas)
    val = set(ideas[: max(1, round(len(ideas) * share))])
    return [r for r in rows if r["idea_id"] not in val], [r for r in rows if r["idea_id"] in val]


# TRL/Transformers keep renaming arguments; map old names to new ones when the old one is gone.
RENAMES = {
    "max_seq_length": "max_length",
    "evaluation_strategy": "eval_strategy",
    "tokenizer": "processing_class",
    "warmup_ratio": "warmup_steps",  # transformers 5 reads a float < 1 in warmup_steps as a ratio
}


def fit_kwargs(fn: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Keep kwargs that fn accepts, renaming ones the installed library has renamed and dropping the rest."""
    params = inspect.signature(fn).parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs  # accepts anything; pass through and let it decide
    out: dict[str, Any] = {}
    for k, v in kwargs.items():
        if k in params:
            out[k] = v
        elif RENAMES.get(k) in params:
            out[RENAMES[k]] = v
        else:
            older = next((old for old, n in RENAMES.items() if n == k and old in params), None)
            if older:
                out[older] = v
            else:
                print(f"note: {getattr(fn, '__name__', fn)} does not take {k!r}; skipping it")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=Path(__file__).with_name("train.yaml"))
    ap.add_argument("--out", type=Path, default=Path("/kaggle/working/scorer"))
    args = ap.parse_args()
    cfg = yaml.safe_load(args.config.read_text())
    t, lo = cfg["train"], cfg["lora"]

    # Unsloth must be imported before trl/transformers so its patches apply.
    # isort: off
    from unsloth import FastLanguageModel
    from unsloth.chat_templates import train_on_responses_only

    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    # isort: on

    model, tok = FastLanguageModel.from_pretrained(
        cfg["base_model"], max_seq_length=cfg["max_seq_length"], load_in_4bit=True
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=lo["r"],
        lora_alpha=lo["alpha"],
        lora_dropout=lo["dropout"],
        target_modules=lo["target_modules"],
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=t["seed"],
    )
    rows = [json.loads(line) for line in args.train.read_text().splitlines() if line.strip()]
    tr, va = split_by_idea(rows, t["validation_share"], t["seed"])
    print(f"train examples {len(tr)}, validation examples {len(va)} (split by idea)")

    def fmt(batch: dict) -> dict:
        return {"text": [tok.apply_chat_template(m, tokenize=False) for m in batch["messages"]]}

    dtr = Dataset.from_list([{"messages": r["messages"]} for r in tr]).map(fmt, batched=True)
    dva = Dataset.from_list([{"messages": r["messages"]} for r in va]).map(fmt, batched=True)
    sft_args = SFTConfig(
        **fit_kwargs(
            SFTConfig.__init__,
            dict(
                dataset_text_field="text",
                max_length=cfg["max_seq_length"],
                per_device_train_batch_size=t["per_device_batch_size"],
                gradient_accumulation_steps=t["gradient_accumulation_steps"],
                num_train_epochs=t["epochs"],
                learning_rate=t["learning_rate"],
                warmup_ratio=t["warmup_ratio"],
                lr_scheduler_type=t["lr_scheduler"],
                weight_decay=t["weight_decay"],
                logging_steps=5,
                eval_strategy="steps",
                eval_steps=20,
                save_strategy="no",
                seed=t["seed"],
                output_dir=str(args.out / "runs"),
                report_to="none",
                fp16=True,
            ),
        )
    )
    trainer = SFTTrainer(
        **fit_kwargs(
            SFTTrainer.__init__,
            dict(model=model, processing_class=tok, train_dataset=dtr, eval_dataset=dva, args=sft_args),
        )
    )
    if t.get("train_on_responses_only"):
        # Qwen2.5 chat markers; only the assistant JSON contributes to the loss.
        trainer = train_on_responses_only(
            trainer, instruction_part="<|im_start|>user\n", response_part="<|im_start|>assistant\n"
        )
    stats = trainer.train()
    log = {
        "settings": cfg,
        "train_examples": len(tr),
        "val_examples": len(va),
        "train_runtime_s": stats.metrics.get("train_runtime"),
        "history": trainer.state.log_history,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "training_log.json").write_text(json.dumps(log, indent=1))
    model.save_pretrained(str(args.out / "adapter"))
    tok.save_pretrained(str(args.out / "adapter"))
    model.save_pretrained_merged(str(args.out / "merged"), tok, save_method="merged_16bit")
    model.save_pretrained_gguf(str(args.out / "gguf"), tok, quantization_method=cfg["export"]["gguf_quantization"])
    # Unsloth writes to gguf/ or gguf_gguf/ depending on its version.
    print("done:", sorted(str(p.relative_to(args.out)) for p in args.out.glob("gguf*/*.gguf")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
