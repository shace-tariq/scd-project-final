#!/bin/sh
# Write the runtime config so one image works in every environment (API_URL empty = same origin via Ingress).
cat > /usr/share/nginx/html/config.js <<CFG
window.APP_CONFIG = { apiUrl: "${API_URL:-}" };
CFG
