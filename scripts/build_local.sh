#!/usr/bin/env bash
# Build every image with Docker Desktop and load it into minikube (no registry push needed).
#   scripts/build_local.sh [tag] [image ...]       e.g. scripts/build_local.sh dev   or   scripts/build_local.sh dev gateway ui
# minikube uses containerd, so images are copied in with `minikube image load`.
set -euo pipefail
TAG="${1:-dev}"; shift || true
REG="${REGISTRY:-docker.io/shacetariqqureshi}"
ALL="gateway orchestrator scouts tools kb analyst ideation validators scorer verdict critic agentops ingestion evaluation ui"
IMAGES="${*:-$ALL}"
cd "$(dirname "$0")/.."
for s in $IMAGES; do
  case $s in ui) f=ui/Dockerfile ;; ingestion|evaluation) f=jobs/$s/Dockerfile ;; *) f=services/$s/Dockerfile ;; esac
  echo "=== $s"
  docker build -f "$f" -t "$REG/scd-$s:$TAG" .
  minikube image load "$REG/scd-$s:$TAG"
done
echo "built and loaded: $IMAGES (tag $TAG)"
