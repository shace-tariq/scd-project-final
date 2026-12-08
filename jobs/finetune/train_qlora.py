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
import json
import random
from pathlib import Path

import yaml


def split_by_idea(rows: list[dict], share: float, seed: int) -> tuple[list[dict], list[dict]]:
    ideas = sorted({r["idea_id"] for r in rows})
    random.Random(seed).shuffle(ideas)
    val = set(ideas[: max(1, round(len(ideas) * share))])
    return [r for r in rows if r["idea_id"] not in val], [r for r in rows if r["idea_id"] in val]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=Path(__file__).with_name("train.yaml"))
    ap.add_argument("--out", type=Path, default=Path("/kaggle/working/scorer"))
    args = ap.parse_args()
    cfg = yaml.safe_load(args.config.read_text())
    t, lo = cfg["train"], cfg["lora"]

    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastLanguageModel
    from unsloth.chat_templates import train_on_responses_only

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
    trainer = SFTTrainer(
        model=model,
        tokenizer=tok,
        train_dataset=dtr,
        eval_dataset=dva,
        args=SFTConfig(
            dataset_text_field="text",
            max_seq_length=cfg["max_seq_length"],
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
    print("done:", sorted(p.name for p in (args.out / "gguf").glob("*.gguf")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
