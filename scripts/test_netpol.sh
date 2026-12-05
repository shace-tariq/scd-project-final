#!/usr/bin/env bash
# Prove the NetworkPolicies: only the tools pod (M5) reaches the internet; pods still reach each other.
set -uo pipefail
NS=idea-validator
probe() {  # $1 deploy, $2 url -> prints OK or BLOCKED
  kubectl -n $NS exec "deploy/$1" -- python -c "
import urllib.request as u
try:
    u.urlopen('$2', timeout=5); print('OK')
except Exception as e:
    print('BLOCKED' if 'timed out' in str(e) or 'Errno' in str(e) else 'OK (http error: %s)' % e)" 2>/dev/null
}
fail=0
check() { got=$(probe "$1" "$2"); printf '%-12s -> %-40s %s\n' "$1" "$2" "$got"; [[ "$got" == $3* ]] || fail=1; }
check tools   https://api.github.com/zen        OK
check kb      https://api.github.com/zen        BLOCKED
check scorer  https://api.groq.com              BLOCKED
check gateway https://example.com               BLOCKED
check gateway http://verdict:8000/health        OK
check scorer  http://tools:8000/health          OK
[ $fail = 0 ] && echo "NETWORK POLICY TEST PASSED" || { echo "NETWORK POLICY TEST FAILED"; exit 1; }
