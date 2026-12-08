#!/usr/bin/env bash
# Create the three Secrets from values typed in the terminal (nothing is written to disk or git).
set -euo pipefail
NS=idea-validator
kubectl get ns $NS >/dev/null 2>&1 || kubectl create ns $NS
read -rsp "Groq API key (gsk_...): " GROQ; echo
read -rsp "GitHub token (optional, Enter to skip): " GH; echo
PG=$(openssl rand -hex 16); JWT=$(openssl rand -hex 32)
if kubectl -n $NS get secret db-secret >/dev/null 2>&1; then
  echo "db-secret exists, keeping it (the database was created with that password)"
else
kubectl -n $NS create secret generic db-secret --from-literal=POSTGRES_USER=ideas --from-literal=POSTGRES_DB=ideas \
  --from-literal=POSTGRES_PASSWORD="$PG" --from-literal=DATABASE_URL="postgresql://ideas:$PG@postgres:5432/ideas" \
  --dry-run=client -o yaml | kubectl apply -f -
fi
kubectl -n $NS get secret app-secret >/dev/null 2>&1 || \
kubectl -n $NS create secret generic app-secret --from-literal=JWT_SECRET="$JWT" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n $NS create secret generic llm-secret --from-literal=API_KEY="$GROQ" --from-literal=GITHUB_TOKEN="$GH" \
  --dry-run=client -o yaml | kubectl apply -f -
echo "secrets created in $NS"
