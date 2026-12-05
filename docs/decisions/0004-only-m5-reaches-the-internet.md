# 0004 Only the tool layer (M5) reaches the internet, including LLM calls

- **Status:** Accepted
- **Context:** The spec allows internet egress only for M5. Scorer, ideation and critic also need a hosted LLM (Groq).
- **Options:** (1) allow egress for every pod that calls the LLM; (2) an egress gateway; (3) M5 also proxies LLM calls (`/llm/v1/chat/completions`).
- **Decision:** (3). Default-deny NetworkPolicy, DNS and same-namespace allowed, and public-internet egress (ports 80/443, private ranges excluded) only for `app: tools`.
- **Why:** One place enforces the allow-list, rate limits, robots.txt and HTML sanitising for pages, and a model allow-list and max-token cap for LLM calls. The Groq key is mounted only in the tools pod. `scripts/test_netpol.sh` shows kb/scorer/gateway blocked and tools allowed.
- **Cost:** One extra hop (a few ms) per LLM call; M5 becomes critical, so it has probes and the callers fall back to rules when it is down.
- **AI use:** Drafted by AI, reviewed by us.
