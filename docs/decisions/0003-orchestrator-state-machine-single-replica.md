# 0003 Explicit state machine in the orchestrator, one replica

- **Status:** Accepted
- **Context:** Runs pause for clarifying answers and spend approvals, call several agents in parallel, and must stay within budgets. A free-form agent loop is hard to test and to cap.
- **Options:** (1) one LLM agent that decides the next step; (2) a framework graph (LangGraph); (3) our own table of states and allowed transitions.
- **Decision:** (3): INTAKE → EVIDENCE → (DEEP_SEARCH after approval) → SCORING → FEATURES → VERDICT → CHALLENGE → CARD, and DISCOVER → IDEATE → VALIDATE_IDEAS → RANK. Every transition is checked against the table and traced.
- **Why:** Each state is unit tested with recorded model replies; budgets, retries and timeouts sit in one place; replay re-runs a verdict from recorded scorer results.
- **Cost:** Live runs are held in memory, so the orchestrator runs as one replica (Recreate on deploy); a restart loses in-flight runs, while finished runs live in Postgres via the gateway. Moving run state to Redis would allow scaling; the gateway (stateless) is the part we autoscale.
- **AI use:** Drafted by AI, reviewed by us.
