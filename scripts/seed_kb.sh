#!/usr/bin/env bash
# Load the committed idea-card snapshot into the knowledge base. Safe to re-run (dedupes).
#   scripts/seed_kb.sh [tag]      tag of the scd-ingestion image (default: dev)
set -euo pipefail
TAG="${1:-dev}"
NS=idea-validator
REG="${REGISTRY:-docker.io/shacetariqqureshi}"
cd "$(dirname "$0")/.."
kubectl -n $NS delete job ingest-snapshot --ignore-not-found
sed -e "s#REGISTRY/ingestion:TAG#${REG}/scd-ingestion:${TAG}#" k8s/jobs/ingest-once.yaml | kubectl apply -f -
if ! kubectl -n $NS wait --for=condition=complete job/ingest-snapshot --timeout=1200s; then
  kubectl -n $NS logs job/ingest-snapshot --tail=40 || true
  exit 1
fi
kubectl -n $NS logs job/ingest-snapshot --tail=5
