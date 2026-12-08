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

| Module | Folder | Status |
| --- | --- | --- |
| M11 Verdict Engine | `services/verdict` | Done: gates, weights, confidence, sensitivity, what-if, 44 tests |
| M1 to M10, M12, M13 | `services/*` | In progress |

## Quick start (development)

```bash
cp .env.example .env              # fill in keys; never commit .env
docker compose up --build         # postgres (pgvector), redis, services
curl localhost:8011/health        # verdict engine
```

Run the checks that CI runs:

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
ruff check . && ruff format --check .
mypy libs/common services/verdict/verdict_engine
pytest
```

## Deploy to Kubernetes (minikube with Calico)

```bash
minikube start --driver=docker --cni=calico --cpus=4 --memory=8192
minikube addons enable metrics-server
kubectl apply -f k8s/
kubectl get pods -n idea-validator
```

Images are tagged with the short commit SHA by Jenkins (`REGISTRY/verdict:TAG` in the manifests is replaced at deploy time).

## Verdict engine (M11)

Rules are in [`config/verdict.yaml`](config/verdict.yaml) and shipped to the cluster as the
`verdict-config` ConfigMap. After changing them run `python scripts/gen_configmaps.py`
(CI fails if the ConfigMap is out of date).

| Endpoint | Purpose |
| --- | --- |
| `POST /verdict` | Six scores + profile + gate inputs in, verdict JSON out |
| `POST /whatif` | Apply score or scope changes to a stored request, returns version + 1 |
| `GET /config` | Rules currently loaded |
| `GET /health`, `/ready`, `/metrics` | Probes and Prometheus metrics |

Decision order: evidence gate, feasibility gate, risk gate, duplicate gate, weighted score (0 to 100),
confidence (below 0.5 abstains), GO / PIVOT / NO-GO from `T_go`, `T_no` and the floor, then a
14-run sensitivity check (each weight +/- 20 percent, least confident score +/- 1) and a search
for the smallest change that reaches a stable GO.

## Team

| Member | Modules |
| --- | --- |
| Member 1 | TBD |
| Member 2 | TBD |
