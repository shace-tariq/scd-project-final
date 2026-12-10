# Scoring model comparison (held-out test ideas, labels NOT hand-checked)

Kaggle run 2026-12-09, T4 GPU. Test set: all 78 examples of the 13 held-out test ideas (split by idea, never seen in
training). Reference labels are the **rule labels** from `finetune.build_dataset` (`label_source: rules`), not human
scores: nobody has hand-checked `test.jsonl` yet, so "MAE" here means distance from the rule labels. The hosted model
was skipped because the Kaggle notebook had no `GROQ_API_KEY` secret attached.

| model | n | MAE | within 1 | valid JSON | real evidence ids | latency (ms) | cost / score |
|---|---|---|---|---|---|---|---|
| base | 78 | 2.454 | 37% | 97% | 78% | 4496.3 | $0.000000 |
| finetuned | 78 | 0.146 | 90% | 92% | 100% | 3019.5 | $0.000000 |
| hosted (gpt-oss-120b) | — | not run | | | | | |

**Largest fine-tuned errors** (the case where fine-tuning did not help is taken from here):

- ft_ac72f92825:feasibility (feasibility): label 5.0, model 2.0 — needs about 20 h of 800 h available [card_01e2dfbdc2#c0]
- ft_362d2d468e:competition (competition): label 4.0, model 2.0 — 1 similar products, nearest similarity 0.76 [card_46b2161f10#c0]
- ft_ac72f92825:risk (risk): label 4.0, model 5.0 — 0 sensitive areas, 0 platform dependencies [card_01e2dfbdc2#c0]
- ft_44ce094f85:differentiation (differentiation): label 3.0, model 2.0 — 2 gaps found, nearest product similarity 0.20 [card_92498ca27a#c0, card_b6e24bd092#c0]
- ft_362d2d468e:learning (learning): label 3.0, model 2.0 — 0 interests matched, 1 new skills [card_46b2161f10#c0]

## Training

| setting | value |
|---|---|
| base model | unsloth/Qwen2.5-1.5B-Instruct (4-bit), QLoRA r 16, alpha 16, all attention + MLP projections |
| trainable parameters | 18.5M (1.18%) |
| data | 306 train examples (51 ideas), 3 epochs, 123 steps, effective batch 8, lr 2e-4 cosine |
| time | 195.8 s on one T4 |
| train loss | 0.834 (step 5) → 0.0018 (step 120) |
| validation loss | 0.052 (step 20) → 0.0069 (step 123) |
| export | GGUF Q4_K_M, 941 MB |

Loss curve: `docs/eval/finetune-loss.png` (values in `docs/eval/finetune-loss.json`).
