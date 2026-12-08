#!/usr/bin/env bash
# Deploy one image tag to the cluster, run migrations, wait for rollouts. Rolls back on failure.
#   scripts/deploy.sh <tag> [--seed]      --seed also loads the idea-card snapshot (first deploy)
set -euo pipefail
TAG="${1:?usage: deploy.sh <tag> [--seed]}"
SEED="${2:-}"
NS=idea-validator
REG="${REGISTRY:-docker.io/shacetariqqureshi}"
cd "$(dirname "$0")/.."

render() {  # $1 = file or dir; swap REGISTRY/<name>:TAG for the real image
  sed -e "s#REGISTRY/\([a-z]*\):TAG#${REG}/scd-\1:${TAG}#g" "$@"
}

kubectl apply -f k8s/00-namespace.yaml
for s in db-secret app-secret llm-secret; do
  kubectl -n $NS get secret $s >/dev/null 2>&1 || { echo "missing secret $s: run scripts/create_secrets.sh first"; exit 1; }
done

# Data stores first, then migrations, then the apps.
kubectl kustomize k8s/ | sed -e "s#\(${REG}/scd-[a-z]*\):latest#\1:${TAG}#g" > /tmp/rendered.yaml
kubectl apply -f k8s/data/ -f k8s/config/ -f k8s/network/
kubectl -n $NS rollout status statefulset/postgres --timeout=180s
kubectl -n $NS rollout status statefulset/redis --timeout=120s

kubectl -n $NS delete job db-migrate --ignore-not-found
render k8s/jobs/migrate.yaml | kubectl apply -f -
kubectl -n $NS wait --for=condition=complete job/db-migrate --timeout=300s

kubectl apply -f /tmp/rendered.yaml

DEPLOYS=$(kubectl -n $NS get deploy -o name)
failed=0
for d in $DEPLOYS; do
  if ! kubectl -n $NS rollout status "$d" --timeout=420s; then
    echo "rollout failed: $d"; failed=1
  fi
done
if [ "$failed" = 1 ]; then
  echo "rolling back"
  for d in $DEPLOYS; do kubectl -n $NS rollout undo "$d" || true; done
  exit 1
fi

if [ "$SEED" = "--seed" ]; then
  kubectl -n $NS delete job ingest-snapshot --ignore-not-found
  render k8s/jobs/ingest-once.yaml | kubectl apply -f -
  kubectl -n $NS wait --for=condition=complete job/ingest-snapshot --timeout=1200s
fi
echo "deployed $TAG"
