# AI-usage log and contribution table (Guide Section 11.2)

Tool for every row: Claude (Claude Code). The "What we changed" column lists what changed after we reviewed or ran the
AI's first version, taken from the git history. Add anything else you changed by hand, and correct any row that does
not match what you did.

| Date | Tool | What we asked for | What we changed | Why |
| --- | --- | --- | --- | --- |
| 2026-12-09 | Claude Code | Read the brief and guide, explain them, set-up steps for a Windows laptop, a 20-hour plan | Chose minikube + Calico, Docker Hub and Groq ourselves (ADR 0007, 0008); dropped Product Hunt and Reddit as sources | Laptop has 6 GB for the cluster; Calico enforces NetworkPolicy; HN, GitHub and DEV have open APIs |
| 2026-12-09 | Claude Code | PR 1: repo skeleton, shared schemas, M11 verdict engine with tests, CI | Pinned trivy-action to a tag that exists; moved the verdict image to a patched Python base | The first CI run failed: the action tag did not exist and the image scan found CRITICAL CVEs |
| 2026-12-09 | Claude Code | PR 2: M5 tool layer, M4 scouts, data-collection workflow, pgvector schema, M6 hybrid KB, M7 niches, ingestion, retrieval gate | Ran collection in GitHub Actions instead of the laptop; recorded the bge-small baseline from the CI run instead of the hash embedder | Rate limits and robots.txt handled by M5 in CI; the gate must compare against the real embedder's numbers |
| 2026-12-09 | Claude Code | PR 3: M10 scorer, M9 validators, M8 debate, M12 critic, M3 orchestrator, M13 AgenticOps | Pinned ruff and mypy versions; fixed a mypy type error in the recorded-LLM test helper | CI and local lint gave different results |
| 2026-12-09 | Claude Code | PR 4: M1 gateway + M2 data, React UI with tests, Dockerfiles for every service | Patched PyJWT, fastembed, pillow and nginx versions | Trivy failed the image scan on CRITICAL CVEs |
| 2026-12-09 | Claude Code | PR 5: Kubernetes manifests, NetworkPolicies, Jenkins pipeline, deploy scripts | Switched the hosted LLM to Groq `openai/gpt-oss-120b` through the M5 egress proxy; gave embedding pods and ingestion jobs a writable model cache | First deploy: pods crashed on read-only root (model cache locks); Groq key is our free option |
| 2026-12-09 | Claude Code | PR 6: evaluation harness, fine-tuning pipeline, model server, rubric examples, decision records | Rubrics v2 with a worked example for every level; recalibrated "relevant evidence" to cosine ≥ 0.60 and reranker ≥ −6 (ADR 0006) | The evidence gate never fired on thin ideas with the first cosine-only threshold |
| 2026-12-09 | Claude Code | Fixes from the first full run on the laptop | Deep-search failure falls back to existing evidence; UI and eval read evidence as a map | A failed deep search used to end the run with no verdict |
| 2026-12-09 | Claude Code | PR 7: make it run on Windows | LF line endings (`.gitattributes`), self-restarting port-forward script, `seed_kb.sh`, shorter keyword queries for deep search | Windows checkouts broke shell scripts in images; `minikube tunnel` did not work; deep search found nothing with long queries |
| 2026-12-09 | Claude Code | Report draft, screenshot checklist, README troubleshooting, ADRs 0007-0008 | ⟨fill in after you edit the report⟩ | ⟨⟩ |
| ⟨date⟩ | — | Labelled set `eval/verdicts/labelled.yaml`: 32 ideas drafted by AI | ⟨Re-labelled by hand in two passes; n labels changed⟩ | Guide Section 10: labels must be human |
| ⟨date⟩ | — | Fine-tuning test set: drafts from the hosted model | ⟨n of 60+ rows corrected in `finetune.check`⟩ | Guide 6: at least 60 examples checked by hand |

## Contribution table

Must match the git history (`git shortlog -sn --all`) and the PR authors and reviewers on GitHub.

Individual project (no teammate).

| Area | ⟨your name, roll no.⟩ |
| --- | --- |
| Modules owned | All (M1 to M13) |
| Pull requests authored / reviewed | All (PRs 1 to 9) |
| Approximate hours | |
| Signature | |
