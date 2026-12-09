# Screenshot checklist (brief Section 6, item 3)

Every screenshot needs a one-line caption in the report appendix (`docs/report.md`). Save them as
`docs/screenshots/S<n>-<name>.png` so the report and the repository match. Commands are for **Git Bash** on the
Windows laptop unless marked PowerShell. `NS=idea-validator`.

Tick each one off as you take it.

## GitHub and CI

- [ ] **S1 Protected main.** GitHub → Settings → Branches → rule for `main`. Turn on: require a pull request,
      1 approval, require status checks (`lint-and-test`, `retrieval-gate`, `ui`, `docker`, `manifests`), block force pushes.
      Screenshot the saved rule.
- [ ] **S2 PR with required checks.** Any merged PR (e.g. PR 1): the bottom of the Conversation tab with
      "All checks have passed" and the approving review. The second member must approve, since you cannot approve
      your own PR.
- [ ] **S3 Merge-conflict PR.** Make one on purpose if none happened: both members edit the same line of
      `config/verdict.yaml` (e.g. `T_go`) on two branches, merge the first, open the second. Screenshot the
      "This branch has conflicts" box, then resolve it (web editor or locally), and screenshot the merge commit.
- [ ] **S4 Green Actions run.** Actions → `pr-checks` → a green run, all jobs expanded in the graph.
- [ ] **S5 Failing Actions run.** On a throwaway branch change an assertion in
      `services/verdict/tests/test_engine.py` (e.g. `70.5` → `71.0`), open a PR, screenshot the red `lint-and-test`
      job with the failing test, then close the PR and delete the branch.

## Jenkins

- [ ] **S6 Green Jenkins run.** `http://localhost:8085` → the pipeline → a green build, stage view visible.
- [ ] **S7 Failing Jenkins run.** Push a branch with the same broken test as S5 (or set a wrong image name);
      screenshot the red stage and the console line `Pipeline failed, nothing promoted`.

## Kubernetes

- [ ] **S8 All pods running.** `kubectl get pods,svc,hpa,cronjobs -n $NS`. Every pod `Running` and `READY 1/1`
      (completed Jobs show `Completed`, which is fine).
- [ ] **S9 Rollout.**
      ```bash
      kubectl -n $NS set image deploy/gateway gateway=shacetariqqureshi/scd-gateway:dev
      kubectl -n $NS rollout status deploy/gateway
      ```
      (Use any other tag you have pushed if `dev` is already the current one; `kubectl -n $NS rollout history deploy/gateway` lists revisions.)
- [ ] **S10 Rollback.** Roll out a bad tag, show it failing, then undo:
      ```bash
      kubectl -n $NS set image deploy/gateway gateway=shacetariqqureshi/scd-gateway:does-not-exist
      kubectl -n $NS get pods -l app=gateway        # ImagePullBackOff, old pods still serving (maxUnavailable 0)
      kubectl -n $NS rollout undo deploy/gateway
      kubectl -n $NS rollout status deploy/gateway
      kubectl -n $NS rollout history deploy/gateway
      ```
- [ ] **S11 NetworkPolicy test.** `scripts/test_netpol.sh` → ends with `NETWORK POLICY TEST PASSED`.
- [ ] **S12 HPA.** `kubectl get hpa -n $NS` (needs the metrics-server addon; wait a minute after start until the
      TARGETS column shows a percentage instead of `<unknown>`).
- [ ] **(for §7 of the report) Requests and limits.** `kubectl top pods -n $NS` once idle and once during a
      Validate run; copy the numbers into the table in report §7.

## Interface

Open the UI (`scripts/port_forward.sh` then <http://localhost:8080>, or `minikube tunnel` then <http://127.0.0.1>).

- [ ] **S13 Profile** saved (skills, hours, team size, goal).
- [ ] **S14 Discover results**: ranked ideas with verdicts and one-line reasons.
- [ ] **S15 Live agent log** while a Validate run is going (agent, tool calls, spend).
- [ ] **S16 Approval prompt** for a deep search stating its cost (submit a niche idea with little evidence).
- [ ] **S17 Verdict card**: gates, six scores with evidence links, weights, confidence, stability.
- [ ] **S18 Challenge**: press Challenge on one claim and show the critic's answer.
- [ ] **S19 What-if version 2**: "What would make this GO?" → apply → version 2, then the compare view.
- [ ] **S20 INSUFFICIENT EVIDENCE**: e.g. labelled idea e29 (thin evidence) and decline the deep search.

## AgenticOps, retrieval, fine-tuning

`kubectl -n $NS port-forward svc/agentops 8090:8000` → <http://localhost:8090/dashboard>.

- [ ] **S21 Trace** of one run: `http://localhost:8090/runs/<run_id>/trace` (run id is on the verdict card).
- [ ] **S22 Dashboard**: cost per verdict, latency per agent, cache hits, fallbacks, approvals, blocked injections.
- [ ] **S23 Drift report**: `kubectl -n $NS create job drift-now --from=cronjob/drift-daily`, wait for it to finish,
      then `http://localhost:8090/drift/latest`.
- [ ] **S24 Retrieval result**: Actions → a `pr-checks` run → `retrieval-gate` job → the step
      "Retrieval quality on 20+ hand-written queries" showing the four-method table.
- [ ] **S25 Fine-tuning**: Kaggle notebook output with the training loss and the last cell's comparison table
      (it also writes `docs/eval/finetune-comparison.md`; commit that file).

## Numbers to copy into the report while you are there

- Evaluation (report §3.3 and §6): `TAG=dev scripts/check_eval.sh 0` runs the eval Job on the cluster; then
  `http://localhost:8090/evals/latest`. For before/after matrices, see the commands in report §3.3.
- Niches (report §4): the analyst niches list or the dashboard.
