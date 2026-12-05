#!/usr/bin/env bash
# End-to-end smoke test against a running deployment: health of every module, then register -> profile ->
# validate (auto-approving any spend prompt) -> verdict card -> cached second call -> what-if version 2.
#   BASE_URL=http://127.0.0.1 scripts/smoke_test.sh        (minikube tunnel / ingress)
set -euo pipefail
BASE="${BASE_URL:-http://127.0.0.1}"
NS=idea-validator
PY=$(command -v python || command -v python3)
py() { "$PY" -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

echo "== module health"
for s in gateway orchestrator scouts tools kb analyst ideation validators scorer verdict critic agentops; do
  kubectl -n $NS exec deploy/gateway -- python -c "import urllib.request as u;u.urlopen('http://$s:8000/ready',timeout=5)" \
    && echo "  $s ready" || { echo "  $s NOT ready"; exit 1; }
done

echo "== user flow"
EMAIL="smoke$(date +%s)@test.dev"
TOKEN=$(curl -sf -XPOST "$BASE/api/auth/register" -H 'content-type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"smoke-test-pw\"}" | py 'd["token"]')
H=(-H "authorization: Bearer $TOKEN" -H 'content-type: application/json')
curl -sf -XPUT "$BASE/api/profile" "${H[@]}" \
  -d '{"skills":["python","react"],"hours_per_week":12,"weeks_available":12,"team_size":2,"goal":"portfolio","compute":"laptop"}' >/dev/null
IDEA='A web app that turns university lecture recordings into searchable notes with timestamps for students who miss classes.'
RUN=$(curl -sf -XPOST "$BASE/api/validate" "${H[@]}" -d "{\"idea\":\"$IDEA\"}")
RID=$(echo "$RUN" | py 'd["run_id"]')
IID=$(echo "$RUN" | py 'd["idea_id"]')
echo "  run $RID"
for i in $(seq 1 120); do
  ST=$(curl -sf "$BASE/api/runs/$RID" "${H[@]}")
  STATE=$(echo "$ST" | py 'd["state"]')
  case "$STATE" in
    DONE) break ;;
    FAILED|CANCELLED) echo "  run ended $STATE: $(echo "$ST" | py 'd.get("error")')"; exit 1 ;;
    AWAITING_APPROVAL) curl -sf -XPOST "$BASE/api/runs/$RID/approve" "${H[@]}" -d '{"approved":true}' >/dev/null ;;
    AWAITING_ANSWER) curl -sf -XPOST "$BASE/api/runs/$RID/answer" "${H[@]}" \
        -d '{"answers":{"customer":"university students","problem":"missing lectures"}}' >/dev/null || true ;;
  esac
  sleep 3
done
[ "$STATE" = DONE ] || { echo "  run did not finish in time"; exit 1; }
VERDICT=$(echo "$ST" | py 'd["result"]["verdict"]["verdict"]')
echo "  verdict: $VERDICT"

AGAIN=$(curl -sf -XPOST "$BASE/api/validate" "${H[@]}" -d "{\"idea\":\"$IDEA\"}" | py 'd["cache_hit"]')
[ "$AGAIN" = True ] && echo "  second call: cache hit" || { echo "  expected a cache hit"; exit 1; }

if [ "$VERDICT" != INSUFFICIENT_EVIDENCE ]; then
  V2=$(curl -sf -XPOST "$BASE/api/ideas/$IID/whatif" "${H[@]}" -d '{"score_changes":{"demand_pain":5}}' | py 'd["version"]')
  [ "$V2" = 2 ] && echo "  what-if created version 2" || { echo "  what-if failed"; exit 1; }
fi
echo "SMOKE TEST PASSED"
