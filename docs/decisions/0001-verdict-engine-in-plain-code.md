# 0001 Verdict decided by plain code, not by a model

- **Status:** Accepted
- **Context:** LLM judges drift and are hard to test. The verdict must be explainable, repeatable and unit tested.
- **Options:** (1) the model outputs the verdict; (2) the model outputs scores and code decides; (3) code only, no model.
- **Decision:** (2). Scorers return six 0 to 5 scores with evidence ids. M11 applies gates, weights, thresholds, confidence and sensitivity.
- **Why:** Same input gives the same output; every gate and threshold edge has a unit test; rules live in a ConfigMap and can be tuned without a rebuild.
- **Cost:** The weights and thresholds are our choice and must be tuned against a labelled set (Guide Section 10).
- **AI use:** Drafted with Claude; reviewed and edited by us.
