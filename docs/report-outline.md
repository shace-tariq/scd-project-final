# Report outline (max 10 pages + screenshots), Project.pdf deliverable 2

Numbers marked ⟨run⟩ come from your own runs; where to get each is in brackets.

1. **Summary and changes from the brief** (½ page). What works end to end; anything descoped (e.g. model server optional on 6 GB minikube).
2. **Architecture** (1 page). Module diagram (M1–M13), request flow for Validate and Discover, where state lives (Postgres, Redis, in-memory runs), why only M5 has internet (ADR 0004).
3. **Verdict design** (1½ pages). Six rubrics v2 with anchors and worked examples (`rubrics/`); gates → weighted score → confidence → thresholds; sensitivity (14 perturbations) and what-would-make-GO; challenge rules. Tuning: before/after confusion matrices and false-GO count ⟨run: `python -m evaluation.run --out eval/results/verdicts.json`, then `python -m evaluation.tune eval/results/verdicts.json --write-report docs/eval/tuning.md`⟩. One worked example end to end (an idea, its evidence ids, scores, verdict card).
4. **Knowledge base** (1 page). Sources and card counts (HN 791, GitHub 716, DEV 730; snapshot 2,237); chunking and dedupe; hybrid + rerank; retrieval table from ADR 0002; niches and trends (M7).
5. **Agents and AgenticOps** (1½ pages). Orchestrator states and budgets; debate rounds; critic checks; tracing, replay, dashboard tiles ⟨screenshot⟩; drift report ⟨run the drift CronJob once⟩; behaviour tests (invalid JSON, timeout, empty source, poisoned page); evaluation metrics ⟨AgenticOps /evals/latest⟩.
6. **Fine-tuning** (1½ pages). Data (count, dimensions, levels, 60+ hand-checked, split by idea); settings (`jobs/finetune/train.yaml`); loss curve ⟨training_log.json⟩; comparison table ⟨`docs/eval/finetune-comparison.md`⟩; one case where fine-tuning did not help and why.
7. **Delivery** (1 page). GitHub Actions checks on PRs; protected main; Jenkins stages; image scanning; rollout and `kubectl rollout undo` ⟨screenshot⟩; NetworkPolicy test output.
8. **Kubernetes** (½ page). Deployments, probes, limits from `kubectl top`, HPA, StatefulSets, CronJobs, Ingress.
9. **Limitations and next steps** (½ page).
10. **AI usage and contributions** (½ page). Link `docs/ai-usage-log.md`; contribution table.

Screenshots (one-line captions): protected main + PR with required checks; Jenkins run; `kubectl get pods,svc,hpa,cronjobs -n idea-validator`; NetworkPolicy test; UI Validate with live agent log; verdict card; INSUFFICIENT EVIDENCE card; what-if v2 and compare; AgenticOps dashboard; drift report; retrieval result; fine-tuning comparison.
