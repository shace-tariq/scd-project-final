# 0006 Relevant evidence = cosine AND reranker score, calibrated on real embeddings

- **Status:** Accepted
- **Context:** The evidence gate (3+ sources on 2+ platforms) and every scorer count "relevant" hits. We first used cosine similarity ≥ 0.55. Running `eval/calibration/similarity_profile.py` with bge-small-en-v1.5 on the 32 labelled ideas (CI run on the `calibrate` branch) showed cosine is compressed: the thin-evidence ideas (sourdough schedules in Multan, tarantula moulting, camel saddles) still had top similarities of 0.60–0.70 and 14–20 "relevant" cards at 0.55, so the gate never fired.
- **Options:** (1) raise the cosine threshold; (2) use the cross-encoder reranker score; (3) both.
- **Decision:** (3). Relevant when cosine ≥ 0.60 **and** reranker score ≥ −6.0 (`idea_common/relevance.py`, ConfigMap `EVIDENCE_MIN_SIM`, `EVIDENCE_MIN_RERANK`). Competitor threshold raised from 0.62 to 0.72 cosine.
- **Why:** Top reranker scores: thin ideas −9.5 to −10.3 (e26: −5.9); ideas with related posts −3 to +2.8. No cosine threshold separates them without also dropping real evidence (at 0.70 most clear-GO ideas keep 0–3 cards and thin ideas still keep 0–1). Top product similarity was 0.66–0.70 for unrelated matches and 0.73–0.78 for real competitors, hence 0.72.
- **Cost:** Most labelled ideas now have fewer than 3 relevant cards in the 2,237-card snapshot, so they reach the deep-search approval step; that is the intended path (live search through M5), but it costs a deep search. Thresholds are tuned on our labelled ideas only; re-run the calibration after a large ingestion.
- **AI use:** Calibration script and analysis drafted by AI; the numbers come from the CI log and were checked by us.
