# 0002 Hybrid search with reranking for the knowledge base

- **Status:** Accepted
- **Context:** Every score must cite evidence, so retrieval quality decides verdict quality. Exact product names (keyword) and paraphrased complaints (meaning) both matter.
- **Options:** (1) vector only (bge-small), (2) keyword only (BM25), (3) hybrid BM25 + vector with RRF fusion, then a cross-encoder reranker.
- **Decision:** (3), with the reranker on by default.
- **Why:** On our 22 hand-written queries over 2,234 cards (CI run, bge-small-en-v1.5): keyword hit@5 0.955 / recall@5 0.627; vector 1.000 / 0.624; hybrid 1.000 / 0.697; hybrid + rerank 1.000 / **0.721**. Reranking gave the best recall@5 but lowered MRR@10 from 0.955 to 0.917, so the gate tracks both and fails if either drops more than 0.02.
- **Cost:** Two ONNX models baked into the KB image (~150 MB), about 1 GiB memory for the KB pod, slower cold start (startup probe allows 5 minutes).
- **AI use:** Drafted by AI; numbers copied from the CI log of the retrieval-gate job and checked by us.
