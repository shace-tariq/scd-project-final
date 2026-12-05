#!/usr/bin/env bash
# Reach the app at http://localhost:${PORT:-8080} without `minikube tunnel` (handy on Windows).
# kubectl port-forward exits after a single broken connection, which the browser shows as
# "Failed to fetch". This loop restarts it so the app stays reachable.
set -u
PORT="${PORT:-8080}"
echo "App: http://localhost:${PORT}  (Ctrl+C to stop)"
while true; do
  kubectl -n ingress-nginx port-forward svc/ingress-nginx-controller "${PORT}:80" || true
  echo "port-forward stopped, restarting in 1s..." >&2
  sleep 1
done
