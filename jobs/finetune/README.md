# M10 fine-tuning (Guide Section 6)

Goal: a small model that is cheaper, faster and more consistent than the hosted one at following the rubric
format and the evidence rule. It never sees or decides a verdict.

| Step | Command | Where |
|---|---|---|
| 1. Drafts (≥300 examples, all 6 dimensions) | Actions → **finetune-data** → Run (needs repo secret `GROQ_API_KEY`), or locally: `python -m finetune.build_dataset --ideas 64` with `LLM_BASE_URL/LLM_MODEL/LLM_API_KEY` set | GitHub Actions / laptop |
| 2. Split by idea (80/20) | `python -m finetune.split` → `data/finetune/split.json` | laptop |
| 3. Hand-check ≥60 test examples | `python -m finetune.check --who "<name>"` (both members; each run saves) | laptop |
| 4. Write train/test files | `python -m finetune.split --write` → `train.jsonl`, `test.jsonl` | laptop |
| 5. Train (QLoRA) | open `train_qlora_kaggle.ipynb` on Kaggle (GPU T4, Internet on), run all | Kaggle |
| 6. Compare base / fine-tuned / hosted | last notebook cell → `docs/eval/finetune-comparison.md` | Kaggle |
| 7. Serve | upload the `.gguf` as a GitHub release asset, build `services/model-server/Dockerfile.llama` with `MODEL_GGUF_URL`, apply `k8s/optional/model-server.yaml` | laptop |

**On the Windows laptop (Git Bash, Docker only):** `scripts/finetune_data.sh draft` (teacher labels, asks for the Groq
key), then `scripts/finetune_data.sh check` (each member), then `scripts/finetune_data.sh write`, commit
`data/finetune/` and push. The committed drafts are rule-labelled (`label_source: rules`, built without a key) so
training is never blocked; `draft` replaces them with teacher labels and keeps the same train/test split.

Set `PYTHONPATH` the same way the tests do (see `pyproject.toml`), for example in PowerShell:
`$env:PYTHONPATH = "libs/common;libs/db;libs/kbcore;services/scorer;services/validators;services/kb;services/analyst;jobs/finetune"`.

**Data rules followed**
- Inputs are captured from the real validators (M9) running on the knowledge-base snapshot, so the training
  prompt is byte-for-byte what M10 receives in production (`scorer_service.scoring.system_prompt` / `build_user_prompt`).
- Ideas come from knowledge-base cards, never from `eval/verdicts/labelled.yaml`.
- Split by idea: no idea appears in both train and test (`split.py` asserts this).
- Hand-checked rows carry `checked: true`, `checked_by` and `changed`; only these are in `test.jsonl`.
- Settings (rank, learning rate, epochs, batch size) are in `train.yaml`; the loss history is saved in `training_log.json`.

**Serving and fallback**: `model_api` validates every reply against the schema and the evidence ids in the prompt,
retries once, then returns 502; M10 then falls back to the hosted model and records the fallback in the trace.
