# 0005 Generate Dockerfiles and Deployments from one table

- **Status:** Accepted
- **Context:** 15 images and 13 Deployments must all follow the same rules (pinned base, non-root, read-only root filesystem, probes, limits). Copy-paste drifts.
- **Options:** (1) hand-written files; (2) Helm chart; (3) small Python generators (`scripts/gen_dockerfiles.py`, `scripts/gen_k8s.py`) with a `--check` mode in CI, plus kustomize for image tags.
- **Decision:** (3).
- **Why:** The files stay plain and readable for grading, a rule change is one edit, and CI fails if anyone edits a generated file by hand. Kustomize maps `REGISTRY/<name>:TAG` to Docker Hub; Jenkins sets the commit SHA.
- **Cost:** Contributors must know to edit the generator; every generated file says so in its first line.
- **AI use:** Drafted by AI, reviewed by us.
