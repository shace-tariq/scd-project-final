# Idea Generator with Go / No-Go: Final Report

CS4032 Software Construction and Development, semester project

Submitted by: **Shace Tariq, 23i-3069** (individual project)

Date: 10 December 2026

Repository: <https://github.com/shace-tariq/scd-project-final>

Screenshots are in the appendix, numbered S1 to S25, and the text points to them where they show a result.

---

## 1. Summary and changes from the brief

We built the full system described in the brief: a web interface and API gateway, a multi-agent backend that runs
the Discover and Validate workflows, a knowledge base of 2,237 idea cards from three public sources, a QLoRA
fine-tuned scoring model with a hosted fallback, a deterministic Verdict Engine, AgenticOps (tracing, budgets,
registry, evaluation, drift, dashboard), and a delivery pipeline (GitHub Actions on every pull request, Jenkins for
delivery) that deploys 14 workloads to Kubernetes (minikube with Calico) on a Windows laptop.

A student can sign up, save a profile, ask for ideas (Discover), submit their own idea (Validate), watch the agents
work live, approve or decline a deep search, read a verdict card, ask "what would make this GO?", challenge a claim,
and compare ideas and versions. The language model never outputs the verdict: it produces evidence-backed scores,
and the Verdict Engine (M11) turns them into GO, PIVOT, NO-GO or INSUFFICIENT EVIDENCE.

**Changes from the architecture in the brief**

| Change | Why |
| --- | --- |
| Sources are Hacker News, GitHub and DEV (not YC, Product Hunt or Reddit). | All three have official public APIs with clear rate limits; Product Hunt and Reddit need app approval and their terms limit storage. |
| The hosted model is Groq `openai/gpt-oss-120b`, called only through M5 (ADR 0007). | Free tier, fast, OpenAI-compatible API; keeps the "only M5 reaches the internet" rule. |
| M10 model server is optional on the laptop (`k8s/optional/model-server.yaml`). | minikube has 6 GB; the GGUF model needs ~1.5 GB. When it is not deployed, M10 falls back to the hosted model and the fallback is traced. |
| "Relevant evidence" uses cosine **and** reranker score (ADR 0006). | Cosine similarity alone never fired the evidence gate on thin ideas. |
| M2 lives inside the gateway service (layered routes, services, repositories) rather than a separate container. | It has no API of its own; the gateway is its only caller. Postgres and Redis are their own StatefulSets. |
| Built by one student instead of a group of two. | Individual submission; the contribution table covers one author. |

## 2. Modules and architecture

The architecture follows Figure 1 of the brief: every module runs in its own container, M1 is the only entrance, and only M5 reaches the internet. Each module maps to a container as follows.

| Module | Container | What it does in our system |
| --- | --- | --- |
| M1 Web UI and API gateway | `ui`, `gateway` | React UI served by nginx; FastAPI gateway with JWT login, rate limits, input rail, verdict cache, Server-Sent Events for live progress. API address is set at runtime (`/config.js`). |
| M2 Profile, session, cache | `gateway` + `postgres`, `redis` | Users, versioned profiles, ideas and versions, verdicts, runs, approvals (Alembic migrations). Cache key = idea + profile version + rubric versions + config version. Cache hits shown on the card. |
| M3 Orchestrator | `orchestrator` | Validate and Discover as explicit state machines; scorers in parallel; retries and timeouts; budgets; stops and asks before a deep search; re-runs only changed dimensions; traces every decision. Single replica (ADR 0003). |
| M4 Scouts | `scouts` + CronJob | HN, GitHub and DEV collectors on a schedule, plus on-demand deep search. Per-source rate limits and failure handling. Internet only through M5. |
| M5 Tool layer | `tools` | The only pod with internet (ADR 0004): domain allow-list, robots.txt, rate limits, response cache, sanitiser that strips instructions aimed at models, LLM egress proxy. |
| M6 Knowledge base | `kb` + `postgres` (pgvector) | Hybrid BM25 + vector search, RRF fusion, cross-encoder reranker (ADR 0002); filters by date, source and niche; card ids for citations; freshness and coverage. |
| M6i Ingestion | Job / CronJob | Dedupe, chunk, embed, upsert. Running twice adds nothing. |
| M7 Niche and trend analyst | `analyst` | KMeans clusters named with c-TF-IDF, monthly series, rising/flat/saturated labels, gap list. |
| M8 Idea generator | `ideation` | Ideator, Gap Analyst and Skeptic debate for at most 3 rounds; every idea cites gap evidence; ideas defeated with evidence are dropped. |
| M9 Validators | `validators` | Demand and pain, Competition and differentiation, Feasibility for this student, Risk. Computed features + model judgment; abstain without evidence ids. |
| M10 Scoring model | `scorer` (+ optional `model-server`) | Fine-tuned model, then hosted model, then rules; every reply schema-checked and evidence ids verified. |
| M11 Verdict engine | `verdict` | Gates, weights, thresholds, confidence, challenge, sensitivity, what-if. Plain Python, rules from a ConfigMap. |
| M12 Critic and guardrails | `critic` | Claim check against evidence, injection defence, input rail, approval above budget. |
| M13 AgenticOps | `agentops` + eval Job, drift CronJob | Traces, replay, budgets view, prompt and rubric registry, evaluation harness, drift reports, dashboard. |
| M14 Platform | GitHub, Actions, Jenkins, Docker Hub, minikube | Protected main, PR checks, Jenkins delivery, one image per module, rollout and rollback. |

**Validate flow.** Gateway → orchestrator → KB retrieval (and, with approval, a deep search through scouts and M5) →
four validators in parallel, each calling M10 → critic checks claims → verdict engine → challenge → sensitivity and
what-if → card stored in Postgres, trace and cost in M13.

**Discover flow.** Gateway → orchestrator → analyst picks niches and gaps that fit the profile → ideation debate
(max 3 rounds) → survivors go through Validate → ranked list with verdict cards.

## 3. Verdict design

### 3.1 Rules (M11)

All values live in `config/verdict.yaml`, which is generated into the `verdict-config` ConfigMap
(`scripts/gen_configmaps.py`; CI fails if they differ). Each verdict records `config_version`, `engine_version` and the
rubric versions it used.

- **Gates first.** Evidence (3+ independent sources on 2+ platforms, else INSUFFICIENT EVIDENCE); Feasibility (build
  effort fits the student's hours, else NO-GO with the hours gap); Risk (no legal or safety blocker, else NO-GO with the
  blocker named); Duplicate (no same-user clone unless Differentiation ≥ 3, else NO-GO with the product named).
- **Weighted score** 0 to 100 from the goal's weights (presets from the brief, unchanged:
  startup 25/20/20/15/15/5, portfolio 15/15/15/25/10/20, course project 10/10/15/35/10/20).
- **Confidence** = 0.7 × mean dimension confidence + 0.3 × min(1, sources / 5). Below 0.5 → INSUFFICIENT EVIDENCE.
- **Thresholds** T_go 70, T_no 50, floor 1.5 on the first five dimensions (the brief's starting values, kept; see §3.3).
- **Challenge.** Each objection the critic accepts lowers the matching score by 0.5 (max 1.0) and its confidence by 0.1.
- **Sensitivity.** 14 re-runs: each of the 6 weights ±20 % (the difference shared in proportion) and the least
  confident score ±1. Any flip → BORDERLINE, and the card shows what flips it.
- **What would make this GO.** Searches half-point raises for the smallest change that gives a stable GO; applying it
  re-runs scorers and engine and stores version 2.

The engine has 44 unit tests covering every gate, each threshold edge, the confidence rule, the challenge rule,
sensitivity, what-if and determinism. The brief's worked example is a test
(`services/verdict/tests/test_engine.py::test_worked_example_*`): score 70.5 → GO, BORDERLINE when the Feasibility
weight drops to 20; raising Competition to 3.0 gives 73.5, a stable GO.

### 3.2 Rubrics

Six versioned rubrics in `rubrics/` (version 2), one per dimension. Each has an anchor for every score 0 to 5, the
computed features it uses, the output schema (`score, confidence, evidence_ids, reason`) and a worked example for
every level (36 examples in total). Example anchors for `demand_pain`: 5 = five or more independent sources on 2+
platforms show the same recurring problem with growth in the last 6 months; 3 = two or three sources, no clear growth;
1 = a single weak or old mention; 0 = no evidence. A rubric change bumps its version, which changes the cache key and
requires a new evaluation run.

### 3.3 Tuning results

Labelled set: `eval/verdicts/labelled.yaml`, 32 ideas with 4 student profiles: 8 clear GO, 11 NO-GO (including
injection attempts), 8 PIVOT/borderline, 5 thin-evidence. The labels were drafted with AI assistance and reviewed by
the author; they have not yet been re-labelled independently (the file still marks them `labelled_by: draft`). The
set is used only for tuning and measuring, never for training M10.

The tooling for Guide Section 10 is complete: `python -m evaluation.run` runs every labelled idea through the deployed
system and records each verdict with its stored verdict request, and `python -m evaluation.tune` replays those requests
through M11 under every candidate T_go, T_no and floor, charging a GO on a human NO-GO three times as much as other
errors and penalising large moves away from the current values. **A full evaluation run on the cluster was not
completed before submission**, so there are no measured before and after confusion matrices, and the thresholds stay
at the brief's starting values (70 / 50 / 1.5). This is the main gap in this report (§8).

What was tuned and measured is the evidence rule, which decides the evidence gate and INSUFFICIENT EVIDENCE.
Before tuning the verdicts we also calibrated what counts as *relevant evidence* (ADR 0006): cosine ≥ 0.60 **and**
reranker ≥ −6.0, competitor match at cosine ≥ 0.72. With cosine alone, thin ideas (e.g. tarantula moulting, camel
saddles) still found 14 to 20 "relevant" cards and the evidence gate never fired.

### 3.4 Worked example

The brief's worked example runs through our engine as a unit test (`test_worked_example_*`), with the same numbers:
goal Portfolio (weights 15/15/15/25/10/20), scores Demand 3.5, Competition 2.0, Differentiation 3.0, Feasibility 4.0,
Risk 3.5, Learning 4.5, all gates passing.

1. Weighted score = (52.5 + 30 + 45 + 100 + 35 + 90) / 5 = **70.5** ≥ T_go 70, no floor breached → GO.
2. Sensitivity: Feasibility weight 25 → 20 with the 5 points shared in proportion gives about 69.9 → PIVOT, so the
   card says **GO, BORDERLINE** and names the Feasibility weight as what flips it.
3. What would make this GO: raise Competition 2.0 → 3.0. Score 73.5, and 73.1 under the same weight change, so
   version 2 is a **stable GO**.

A live verdict card from the deployed system, with its evidence links, is in screenshot S17; the what-if version 2 is
in S19.

## 4. Knowledge base

| Source | API | Cards in snapshot |
| --- | --- | --- |
| Hacker News | Algolia HN Search API (Ask/Show HN, comments) | 791 |
| GitHub | REST search API (repositories, issues) | 716 |
| DEV | Forem public API (articles) | 730 |
| **Total** | | **2,237** (brief requires 1,500 from 3+ sources) |

Collection ran in GitHub Actions (`collect-data.yml`) with the M5 tool layer in front of every request, respecting
robots.txt and per-source rate limits, and committed the snapshot to `data/snapshot/cards.jsonl`. No personal data is
kept beyond public usernames in source links. Ingestion dedupes by card id and a normalised-text key, chunks text
while keeping the card id on every chunk, embeds with `BAAI/bge-small-en-v1.5` (384-d, ONNX via fastembed) and upserts
into pgvector; running it twice adds nothing.

**Retrieval quality** on 22 hand-written queries (`eval/retrieval/queries.yaml`), CI run with bge-small:

| Method | hit@5 | recall@5 | MRR@10 |
| --- | --- | --- | --- |
| Keyword (BM25) | 0.955 | 0.627 | 0.939 |
| Vector | 1.000 | 0.624 | not recorded |
| Hybrid (RRF) | 1.000 | 0.697 | 0.955 |
| **Hybrid + rerank (used)** | **1.000** | **0.721** | **0.917** |

The retrieval gate in CI (`eval/retrieval/test_retrieval_gate.py`) fails a pull request if hit@5, recall@5 or MRR@10
drops more than 0.02 below `eval/retrieval/baseline.json`.

**Niches (M7).** M7 clusters the card embeddings with KMeans, names each cluster with c-TF-IDF, builds a monthly
series per niche, labels it rising, flat or saturated, and lists gaps (complaints with no matching product) that feed
M8 and M9. The niches Discover picked for a profile are visible in screenshot S14.

## 5. Fine-tuning (M10)

**Data.** Inputs are captured from the real validators running on the knowledge base, so the training prompt is
exactly what M10 receives in production. 384 examples (64 per dimension, all six dimensions) from 64 ideas built from
KB cards, never from the labelled verdict set. Split 80/20 **by idea**: 306 train examples (51 ideas), 78 test
examples (13 ideas); no idea is in both. The labels used for this run are the **feature rules** (`label_source:
rules`), because the drafts were built without a Groq key; 215 of 384 drafts are abstentions (no relevant evidence
under the ADR 0006 rule). The drafts were built where the bge-small embedding model could not be downloaded, so the
evidence in the training prompts was retrieved with the fallback hash embedder rather than bge-small. The test set has
not been hand-checked yet, so the comparison below is against the rule labels, not human scores.

**Settings** (`jobs/finetune/train.yaml`): base `Qwen2.5-1.5B-Instruct` (4-bit, Unsloth), QLoRA r = 16, alpha = 16,
all attention and MLP projections (18.5M trainable parameters, 1.18 %), 3 epochs = 123 steps, learning rate 2e-4 with
cosine schedule, effective batch 8, loss on responses only. Trained on one Kaggle T4 in 195.8 s. Train loss fell from
0.83 to 0.0018 and validation loss from 0.052 to 0.0069 (Figure 2). Exported to GGUF Q4_K_M (941 MB) for CPU serving.

![Figure 2. Training and validation loss (log scale).](eval/finetune-loss.png)

**Comparison on the 78 held-out test examples** (`docs/eval/finetune-comparison.md`; reference = rule labels):

| Model | MAE vs label | Within 1 point | Valid JSON | Real evidence ids | Latency / score | Cost / score |
| --- | --- | --- | --- | --- | --- | --- |
| Base Qwen2.5-1.5B | 2.454 | 37 % | 97 % | 78 % | 4,496 ms | $0 |
| Fine-tuned (ours) | **0.146** | **90 %** | 92 % | **100 %** | **3,020 ms** | $0 |
| Hosted gpt-oss-120b | not run (no Groq secret attached in Kaggle) | | | | | |

Fine-tuning taught the small model the rubric format and the evidence rule: it cites only evidence ids from the
prompt (100 % vs 78 %), lands within one point of the label 90 % of the time instead of 37 %, and answers about a
third faster. Two caveats. First, the labels come from the same feature rules that the training
data used, so the low MAE shows the model reproduces the rules on unseen ideas; it does not show agreement with
human judgment. Second, valid JSON **dropped** from 97 % to 92 % (6 of 78 replies): M10 catches these with its schema
check, retries once and then falls back to the hosted model, so they cost a fallback, not a wrong score.

**A case where fine-tuning did not help.** Idea `ft_ac72f92825` (a small open-source tool for maintainers of a
digital-health framework), Feasibility, for the founder profile (800 hours available). The label is 5.0 and the
fine-tuned model wrote the correct reason, "needs about 20 h of 800 h available", then gave a score of **2.0**. It
learned to copy the computed features into the reason but not how they map to a score: only 19 of the 64 Feasibility
drafts are non-abstaining, so the training set held very few scored Feasibility examples, and the model's score
contradicts its own reason. The same idea's Risk was scored 5 against a label of 4. Scores that are a fixed function
of computed numbers are better left to code (as M11 already does for gates) or need many more scored examples.

**Serving.** The model server answers `POST /score`, `/health`, `/ready`; every reply is validated against the schema
and the evidence ids in the prompt, retried once, then M10 falls back to the hosted model and records the fallback.

## 6. AgenticOps results (M13)

- **Tracing.** Every agent step, tool call and model call writes a record under one run id (JSON lines to stdout and
  to AgenticOps). `POST /replay/{run_id}` on the orchestrator re-runs a finished Validate run from its recorded scorer results, with no model or tool calls.
- **Budgets** (`config/budgets.yaml`): Validate ≤ $0.03, 40k tokens, 80 steps, 20 pages; Discover ≤ $0.10,
  150k tokens, 400 steps, 40 pages. A deep search is estimated at $0.04, more than a Validate budget, so the
  orchestrator always stops and asks first.
- **Registry.** Prompts in `prompts/`, rubrics in `rubrics/`, each versioned; every verdict records the versions.
- **Evaluation harness** runs as a Kubernetes Job and nightly from Jenkins: agreement, confusion matrix, false GOs,
  and behaviour checks (tools used, evidence cited, budget kept, injection resisted). Its full run on the labelled set
  was not completed before submission (§3.3).
- **Behaviour tests** with recorded model replies: invalid JSON from a scorer, tool timeout, empty source, poisoned
  page. All run in CI without a model.
- **Drift report** after each ingestion: freshness, niche coverage and verdict distribution shift (screenshot S23).
- **Dashboard** (`/dashboard` on agentops): cost per verdict, latency per agent, cache hit rate, fallbacks, approvals
  and blocked injections (screenshot S22; one run's trace in S21).

## 7. Platform

**GitHub.** `main` is protected: pull request required, all `pr-checks` jobs required, no force-push. As this is an
individual project there is no second reviewer, so the required approval count is 0 and the green checks act as
the merge gate. Work went through stacked feature branches (PRs 1 to 9), merged down into `main` in dependency order. Screenshot S3 shows the merge-conflict pull request and
its resolution.

**GitHub Actions** (`.github/workflows/pr-checks.yml`, every pull request): ruff lint and format, mypy, all Python unit
tests (149 test functions including the verdict engine), UI component tests (Vitest), the retrieval quality gate,
Docker build of every image, Trivy scan (fails on CRITICAL), generated-file and Kubernetes manifest validation.
Two more workflows collect data and build fine-tuning drafts.

**Jenkins** (`Jenkinsfile`, Jenkins in Docker on the minikube network, a Multibranch Pipeline that re-scans the repository on a timer because a GitHub webhook cannot reach the laptop): tests → build and
tag by commit SHA → Trivy → push to Docker Hub → deploy to minikube → smoke test → NetworkPolicy test → evaluation gate;
nightly builds run the full evaluation and compare with the stored baseline. Any failure stops the pipeline and
nothing is promoted. The kubeconfig and Docker Hub token are Jenkins credentials, not in the repository.

**Kubernetes** (namespace `idea-validator`, `k8s/`): 13 Deployments with Services, Postgres (pgvector) and Redis
StatefulSets with PVCs, CronJobs for scouts, ingestion and drift, Jobs for migrations, seeding and evaluation, one
Ingress, ConfigMaps for verdict rules, budgets and tool allow-list, a Secret for the Groq key and DB password.
Every container has liveness and readiness probes, requests and limits, runs as non-root with a pinned image tag.
RollingUpdate with `maxUnavailable: 0`; rollback with `kubectl rollout undo`. HPA on gateway (2 to 5 replicas at 70 %
CPU) and verdict (2 to 4), with a PodDisruptionBudget on the gateway.

**NetworkPolicy** (Calico): default deny for ingress and egress, then allow DNS to kube-system, traffic within the
namespace, the ingress controller, and internet egress only for pods labelled `app: tools` (M5).
`scripts/test_netpol.sh` shows `kb → api.github.com BLOCKED`, `scorer → api.groq.com BLOCKED`,
`gateway → example.com BLOCKED`, `tools → api.github.com OK`, and service-to-service calls OK.

**Requests and limits.** Requests sit near what `kubectl top pods -n idea-validator` showed for idle pods during
development, and limits leave room for the peaks seen while running Validate and Discover. The KB and analyst pods
load the ONNX embedding and reranker models, so they get the most memory.

| Workload | Request (CPU / memory) | Limit (CPU / memory) |
| --- | --- | --- |
| gateway | 100m / 192Mi | 1 / 512Mi |
| kb (embedder + reranker) | 100m / 512Mi | 1500m / 1280Mi |
| analyst | 100m / 512Mi | 1500m / 1280Mi |
| orchestrator | 100m / 192Mi | 1 / 512Mi |
| verdict | 50m / 128Mi | 500m / 256Mi |
| other agents (each) | 50m / 128Mi | 500m / 256Mi |
| ui | 10m / 32Mi | 200m / 64Mi |

A per-pod measurement table was not recorded for this report; screenshot S12 shows the HPA with current CPU use.

## 8. Known limits and next steps

- **Evidence is thin for many ideas.** After calibration most labelled ideas have fewer than 3 relevant cards in the
  snapshot, so they need a deep search. Next: ingest more sources and run scouts more often.
- **Verdict tuning not run.** The evaluation harness and tuner are built, but the full run on the labelled set was not
  completed, so there are no before and after confusion matrices and the thresholds are the brief's defaults. The
  labelled set is also small (32 ideas) and its labels are AI-assisted drafts. Next: re-label by hand, run
  `evaluation.run` and `evaluation.tune`, and store the tuned values in the ConfigMap.
- **Small model, rule labels.** The 1.5B scorer was trained and measured on rule labels, so it reproduces the rules
  rather than human judgment, sometimes contradicts its own computed features (§5) and gives invalid JSON 8 % of the time (caught by the
  schema check and the hosted fallback). Next: teacher labels, hand-checked test data, more extreme profiles.
- **Single-node cluster.** minikube on a 6 GB laptop; the model server is optional and Postgres is not replicated.
- **Hosted LLM dependency.** Groq free-tier rate limits can slow Discover; budgets and caching limit the impact.
- **Orchestrator is one replica** (ADR 0003): run state is in memory between steps, so a pod restart loses in-flight
  runs (finished verdicts are in Postgres).

## 9. AI usage and contribution

AI coding tools (Claude Code) were used throughout; the full log with what we changed and why is
`docs/ai-usage-log.md`, and each decision record in `docs/decisions/` has an "AI use" line. This is an individual project: the author
reviewed every pull request and can explain every module.

| Area | Shace Tariq, 23i-3069 |
| --- | --- |
| Modules owned | All (M1 to M13) |
| Pull requests authored / reviewed | All (PRs 1 to 12) |
| Approximate hours | ________ |
| Signature | ________________ |

---

## Appendix: screenshots

Each screenshot goes under its line; the line is its caption.

**S1.** Branch protection on `main`: PR required, required status checks listed.

> *[Paste screenshot S1 here]*

**S2.** A pull request showing all required checks passing.

> *[Paste screenshot S2 here]*

**S3.** The merge-conflict pull request: GitHub's conflict notice, then the resolved merge commit.

> *[Paste screenshot S3 here]*

**S4.** A green GitHub Actions run of `pr-checks` (all jobs).

> *[Paste screenshot S4 here]*

**S5.** A failing GitHub Actions run (e.g. a deliberately broken verdict test) with the failing step open.

> *[Paste screenshot S5 here]*

**S6.** A green Jenkins run: stage view with every stage passed.

> *[Paste screenshot S6 here]*

**S7.** A failing Jenkins run: the failed stage and "Pipeline failed, nothing promoted".

> *[Paste screenshot S7 here]*

**S8.** `kubectl get pods,svc,hpa,cronjobs -n idea-validator`: all pods Running and Ready.

> *[Paste screenshot S8 here]*

**S9.** A rollout: `kubectl set image` then `kubectl rollout status deploy/gateway`.

> *[Paste screenshot S9 here]*

**S10.** A rollback: `kubectl rollout undo deploy/gateway` and `kubectl rollout history`.

> *[Paste screenshot S10 here]*

**S11.** NetworkPolicy test: `scripts/test_netpol.sh` output ending in NETWORK POLICY TEST PASSED.

> *[Paste screenshot S11 here]*

**S12.** HPA: `kubectl get hpa -n idea-validator` with current CPU and replica counts.

> *[Paste screenshot S12 here]*

**S13.** UI: profile page saved.

> *[Paste screenshot S13 here]*

**S14.** UI: Discover results, ranked ideas with verdicts and reasons.

> *[Paste screenshot S14 here]*

**S15.** UI: live agent log during Validate, with tool calls and spend.

> *[Paste screenshot S15 here]*

**S16.** UI: the deep-search approval prompt stating its cost.

> *[Paste screenshot S16 here]*

**S17.** UI: a full verdict card (gates, six scores with evidence links, weights, confidence, stability).

> *[Paste screenshot S17 here]*

**S18.** UI: Challenge on a claim and the critic's answer.

> *[Paste screenshot S18 here]*

**S19.** UI: "What would make this GO?" applied, showing version 2 and the comparison.

> *[Paste screenshot S19 here]*

**S20.** UI: an INSUFFICIENT EVIDENCE card stating what was missing.

> *[Paste screenshot S20 here]*

**S21.** AgenticOps: a run trace.

> *[Paste screenshot S21 here]*

**S22.** AgenticOps: the dashboard.

> *[Paste screenshot S22 here]*

**S23.** AgenticOps: a drift report.

> *[Paste screenshot S23 here]*

**S24.** Retrieval result: the CI log of the retrieval gate with the four-method table.

> *[Paste screenshot S24 here]*

**S25.** Kaggle training: notebook output with the loss curve and the comparison table.

> *[Paste screenshot S25 here]*
