export const scores = ["demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"].map((d, i) => ({
  dimension: d,
  score: i === 0 ? 2.0 : 4.0,
  confidence: 0.8,
  evidence_ids: [`card_${i}#c0`],
  reason: "because",
}));

export const goVerdict = {
  idea_id: "i1", version: 1, run_id: "r1", verdict: "GO", stability: "STABLE", score: 76.4, confidence: 0.82,
  gates: { evidence: "pass", feasibility: "pass", risk: "pass", duplicate: "pass" }, gate_messages: {},
  weights: { demand_pain: 0.25, competition: 0.15, differentiation: 0.2, feasibility: 0.2, risk: 0.1, learning: 0.1 },
  thresholds: { go: 70, no_go: 50 }, scores, weakest_dimension: "demand_pain", reasons: ["Strong evidence of pain"],
  missing: [], what_would_make_go: [], sensitivity: { runs: 14, flipped: 0, flips: [] }, versions: {},
};

export const borderline = {
  ...goVerdict, verdict: "PIVOT", stability: "BORDERLINE", score: 62.0,
  what_would_make_go: [{ change: "raise demand_pain from 2.0 to 3.5", new_verdict: "GO", new_score: 71.2 }],
  sensitivity: { runs: 14, flipped: 2, flips: [{ perturbation: "demand_pain weight +20%", score: 60, verdict: "NO-GO" }] },
};

export const insufficient = {
  ...goVerdict, verdict: "INSUFFICIENT_EVIDENCE", score: null, confidence: 0.2,
  gates: { evidence: "fail" }, gate_messages: { evidence: "found 1 source on 1 platform" },
  missing: ["2 more relevant sources", "a second platform"],
};
