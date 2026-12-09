# Idea Generator with Go / No-Go

CS4032 Software Construction and Development, semester project.

An interactive multi-agent system that helps a student choose a project. It collects ideas from
public sources, maps niches and trends, proposes ideas that fit a student profile (**Discover**),
and returns an evidence-backed **GO / PIVOT / NO-GO / INSUFFICIENT EVIDENCE** verdict for an idea
(**Validate**). Language models only produce scores with evidence; the verdict comes from plain,
unit-tested code (M11).

## Repository layout

| Path | Contents |
| --- | --- |
| `libs/common/` | Shared Pydantic schemas (idea card, profile, evidence, dimension score, verdict, trace) |
| `services/` | One folder and one Dockerfile per module (gateway, ui, orchestrator, scouts, tools, kb, analyst, ideation, validators, scorer, verdict, critic, agentops) |
| `jobs/` | Ingestion, fine-tuning, evaluation |
| `config/` | Verdict rules (weights, thresholds, floor), budgets |
| `rubrics/` | Versioned scoring rubrics, one per dimension |
| `eval/` | Labelled sets, retrieval queries, results |
| `k8s/` | Kubernetes manifests (namespace `idea-validator`) |
| `scripts/` | Helper scripts (ConfigMap generation, smoke tests) |
| `docs/` | Report, decision records, AI-usage log |

## Modules

| Module | Folder | What it does |
| --- | --- | --- |
| M1 Gateway + UI | `services/gateway`, `ui/` | JWT auth, rate limits, input rail, verdict cache, SSE live events; React UI |
| M2 App data | `services/gateway` (store), `libs/db` | Users, versioned profiles, ideas and versions, verdicts, runs, approvals (Postgres, Alembic) |
| M3 Orchestrator | `services/orchestrator` | State machine for Validate and Discover, budgets, approvals, retries, replay |
| M4 Scouts | `services/scouts` | HN, GitHub, DEV collectors (CronJob) and on-demand deep search |
| M5 Tool layer | `services/tools` | The only pod with internet: allow-list, robots.txt, rate limits, cache, sanitising, LLM egress |
| M6 Knowledge base | `services/kb`, `libs/kbcore` | Cards + chunks in pgvector, hybrid BM25 + vector search, reranker, evidence |
| M7 Analyst | `services/analyst` | Niches (KMeans + c-TF-IDF), trends, gaps, profile matching |
| M8 Ideation | `services/ideation` | Ideator / Gap analyst / Skeptic debate, at most 3 rounds |
| M9 Validators | `services/validators` | Demand, competition, feasibility, risk scorers and gate facts |
| M10 Scorer | `services/scorer`, `services/model-server`, `jobs/finetune` | Fine-tuned model → hosted model → rules; schema-checked; QLoRA pipeline |
| M11 Verdict engine | `services/verdict` | Gates, weights, thresholds, confidence, sensitivity, what-if (plain code) |
| M12 Critic | `services/critic` | Claim checks against evidence, input rail, approval policy |
| M13 AgenticOps | `services/agentops`, `jobs/evaluation` | Traces, dashboard, drift, registry, evaluation harness |

## Run it on minikube (Windows laptop)

Prerequisites: Docker Desktop, minikube started with `--cni=calico`, addons `ingress` and `metrics-server`, kubectl, Git for Windows (for Git Bash).

In **Git Bash** from the repository root:

```bash
scripts/build_local.sh dev            # builds all 15 images and loads them into minikube (first time ~20-30 min)
scripts/create_secrets.sh             # asks for the Groq key in the terminal; nothing is saved to files
scripts/deploy.sh dev --seed          # Postgres/Redis, migrations, all modules, then loads the 2,237-card snapshot
# (if a rollout failed, the snapshot was not loaded: run scripts/seed_kb.sh dev once the pods are up)
kubectl -n idea-validator get pods
```

Or create the secrets from PowerShell with `.\scripts\create_secrets.ps1`.

Then in an **admin PowerShell**: `minikube tunnel` and open <http://127.0.0.1>.
If the tunnel doesn't work (common on Windows), run `scripts/port_forward.sh` in Git Bash and open
<http://localhost:8080> instead; it restarts `kubectl port-forward` whenever a connection drops it. The AgenticOps dashboard:
`kubectl -n idea-validator port-forward svc/agentops 8090:8000` → <http://localhost:8090/dashboard>.

Checks: `BASE_URL=http://127.0.0.1 scripts/smoke_test.sh`, `scripts/test_netpol.sh`, `TAG=dev scripts/check_eval.sh 8`.

### Try it (5 minutes)

1. Sign up, open **Profile**, set skills, hours per week, team size and goal, save.
2. **Discover**: pick a niche (or leave it empty) and run. Ranked ideas appear with a verdict and a reason each.
3. **Validate**: paste an idea, e.g. *"A GitHub Action that reads a failing CI log and posts a comment saying which
   step failed and why"*. Watch the live agent log. If evidence is thin, you are asked to approve a deep search and
   shown its cost.
4. On the verdict card: open an evidence link, press **Challenge** on a claim, then **What would make this GO?** and
   apply it to get version 2. **History** compares versions and ideas.
5. For INSUFFICIENT EVIDENCE, validate something very niche (e.g. *"a moulting tracker for pet tarantulas"*) and decline the deep search.

### Troubleshooting (Windows)

| Symptom | Fix |
| --- | --- |
| `bash\r: No such file or directory` or `set: pipefail: invalid option` | The clone has CRLF line endings. `.gitattributes` forces LF; after pulling it, commit or stash your edits, then run `git rm --cached -r . -q && git reset --hard` to re-checkout with LF. |
| <http://127.0.0.1> refuses to connect | `minikube tunnel` is not running or not in an admin PowerShell. Use `scripts/port_forward.sh` and <http://localhost:8080>. |
| Port-forward drops after a while | Normal on Windows; `scripts/port_forward.sh` restarts it. Keep that window open. |
| Validate always says INSUFFICIENT EVIDENCE | The knowledge base is empty: run `scripts/seed_kb.sh dev`. Check with `kubectl -n idea-validator logs job/ingest-snapshot`. |
| `kb` or `analyst` pod restarting / `OOMKilled` | minikube has too little memory: `minikube stop && minikube start --memory 6144 --cpus 4 --cni=calico`. |
| `ErrImagePull` or `ImagePullBackOff` with tag `dev` | The image is not inside minikube: re-run `scripts/build_local.sh dev` (it copies every image in with `minikube image load`). |
| `kubectl top` / HPA shows `<unknown>` | `minikube addons enable metrics-server`, wait a minute. |
| Scorers fail with 401 from the LLM | The Groq key Secret is missing or wrong: re-run `scripts/create_secrets.sh`, then `kubectl -n idea-validator rollout restart deploy/tools`. |

## Jenkins (CD)

`.\jenkins\start-jenkins.ps1` (PowerShell) builds a Jenkins image with docker + kubectl, runs it on the minikube
network and prints the admin password. Open <http://localhost:8085>, install the suggested plugins, add a
**Username with password** credential `dockerhub` (Docker Hub username + access token), and create a
**Multibranch Pipeline** for this repository. Pipeline: tests → build → Trivy scan → push → deploy → smoke test →
NetworkPolicy check → evaluation gate; nightly builds run the full evaluation.

## Development

```bash
pip install -r requirements-dev.txt
ruff check . && ruff format --check . && mypy libs/common services/verdict/verdict_engine
EMBEDDER=hash RERANKER=overlap pytest          # all Python modules, no model downloads
cd ui && npm ci && npm test                    # UI component tests
python eval/retrieval/run_eval.py              # retrieval quality (downloads bge-small)
```

Generated files: `scripts/gen_dockerfiles.py`, `scripts/gen_k8s.py`, `scripts/gen_configmaps.py` (CI checks them).

## Documents

- Final report (draft, with screenshot placeholders): `docs/report.md`
- Screenshot checklist with the command for each one: `docs/screenshots.md`
- Decision records: `docs/decisions/` (0001-0008)
- AI-usage log and contribution table: `docs/ai-usage-log.md`
- Rubrics, one per dimension with a worked example per level: `rubrics/`
- Labelled verdict set: `eval/verdicts/labelled.yaml`; retrieval queries: `eval/retrieval/queries.yaml`
- Fine-tuning steps: `jobs/finetune/README.md`

## Reproduce the report's numbers

| Number | Command |
| --- | --- |
| Retrieval table (§4) | `python eval/retrieval/run_eval.py` (or the `retrieval-gate` job log in Actions) |
| Verdict confusion matrices (§3.3) | `python -m evaluation.run --out eval/results/verdicts.json` then `python -m evaluation.tune eval/results/verdicts.json --write-report docs/eval/tuning.md` |
| Evaluation on the cluster (§6) | `TAG=dev scripts/check_eval.sh 0`, then `/evals/latest` on AgenticOps |
| Fine-tuning comparison (§5) | last cell of `jobs/finetune/train_qlora_kaggle.ipynb` → `docs/eval/finetune-comparison.md` |
| Requests and limits (§7) | `kubectl top pods -n idea-validator` idle and during a Validate run |
| NetworkPolicy (§7) | `scripts/test_netpol.sh` |
