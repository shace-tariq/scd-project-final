# 0007 Hosted model: Groq `openai/gpt-oss-120b`, reached only through M5

- **Status:** Accepted
- **Context:** The scorers, the debate agents and the critic need a capable hosted model (the fine-tuned 1.5B model covers only scoring, and is optional on the laptop). We have no paid API budget, and the brief says only M5 may reach the internet.
- **Options:** (1) OpenAI or Anthropic paid API; (2) a local model through Ollama for everything; (3) Groq free tier with an OpenAI-compatible API.
- **Decision:** (3) `openai/gpt-oss-120b` on Groq, reasoning effort low, called through the M5 egress proxy (`/llm/...` on the tools service). The key is a Kubernetes Secret created by `scripts/create_secrets.sh`, never in the repository.
- **Why:** Free tier, fast enough for four parallel scorers, and the OpenAI-compatible API means the scorer, model server fallback and fine-tuning comparison share one client. Going through M5 keeps the NetworkPolicy simple (only `app: tools` has egress) and puts LLM calls under the same rate limits, budgets and traces as web requests. A local 7B+ model does not fit next to 14 services in 6 GB.
- **Cost:** Free-tier rate limits can slow Discover (many calls); budgets and the verdict cache limit the impact. An external dependency: if Groq is down, M10 falls back to rule-based scores and the cards say so.
- **AI use:** Drafted by AI; model choice and settings were ours after comparing options.
