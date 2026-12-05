const LABELS = { GO: "GO", PIVOT: "PIVOT", "NO-GO": "NO-GO", INSUFFICIENT_EVIDENCE: "INSUFFICIENT EVIDENCE" };
const DIM_NAMES = {
  demand_pain: "Demand / pain",
  competition: "Competition",
  differentiation: "Differentiation",
  feasibility: "Feasibility",
  risk: "Risk",
  learning: "Learning value",
};
export const dimName = (d) => DIM_NAMES[d] || d;

// The orchestrator sends evidence as { id: {url, quote, ...} }; older results used a list.
function evidenceItem(evidence, id) {
  if (!evidence) return null;
  if (Array.isArray(evidence)) return evidence.find((e) => e.evidence_id === id) || null;
  return evidence[id] || null;
}

export function ScoreBar({ score }) {
  if (score === null || score === undefined) return <span className="muted">abstained</span>;
  return (
    <span className="bar" aria-label={`score ${score} of 5`}>
      <span className="fill" style={{ width: `${(score / 5) * 100}%` }} />
      <span className="num">{Number(score).toFixed(1)}</span>
    </span>
  );
}

export default function VerdictCard({ verdict, evidence = null, cacheHit = false }) {
  if (!verdict) return null;
  const v = verdict;
  const cls = "verdict v-" + v.verdict.replace(/[^A-Z]/g, "").toLowerCase();

  if (v.verdict === "INSUFFICIENT_EVIDENCE") {
    return (
      <section className={cls} data-testid="verdict-card">
        <h2>{LABELS[v.verdict]}</h2>
        <p>
          The system will not guess. It needs at least 3 relevant sources on 2 platforms before it gives a verdict.
        </p>
        {v.gate_messages && v.gate_messages.evidence && <p className="muted">{v.gate_messages.evidence}</p>}
        {v.missing && v.missing.length > 0 && (
          <>
            <h3>What is missing</h3>
            <ul>{v.missing.map((m) => <li key={m}>{m}</li>)}</ul>
          </>
        )}
        <p className="muted">Try describing the customer and the problem more concretely, or approve a deep search.</p>
      </section>
    );
  }

  return (
    <section className={cls} data-testid="verdict-card">
      <header className="verdict-head">
        <h2>{LABELS[v.verdict] || v.verdict}</h2>
        <div className="pills">
          {v.stability === "BORDERLINE" && <span className="pill warn">BORDERLINE</span>}
          {cacheHit && <span className="pill">cached</span>}
          <span className="pill">score {v.score === null ? "–" : v.score.toFixed(1)} / 100</span>
          <span className="pill">confidence {(v.confidence * 100).toFixed(0)}%</span>
          <span className="pill muted">v{v.version}</span>
        </div>
      </header>

      {v.reasons && v.reasons.length > 0 && (
        <ul className="reasons">{v.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
      )}

      <h3>Gates</h3>
      <ul className="gates">
        {Object.entries(v.gates || {}).map(([g, s]) => (
          <li key={g} className={`gate g-${s}`}>
            <b>{g}</b>: {s}
            {v.gate_messages && v.gate_messages[g] ? ` – ${v.gate_messages[g]}` : ""}
          </li>
        ))}
      </ul>

      <h3>Scores</h3>
      <table className="scores">
        <thead>
          <tr><th>Dimension</th><th>Score</th><th>Weight</th><th>Conf.</th><th>Evidence</th></tr>
        </thead>
        <tbody>
          {v.scores.map((s) => (
            <tr key={s.dimension} className={v.weakest_dimension === s.dimension ? "weakest" : ""}>
              <td title={s.reason}>{dimName(s.dimension)}</td>
              <td><ScoreBar score={s.score} /></td>
              <td>{v.weights && v.weights[s.dimension] !== undefined ? (v.weights[s.dimension] > 1 ? v.weights[s.dimension] : v.weights[s.dimension] * 100).toFixed(0) + "%" : ""}</td>
              <td>{(s.confidence * 100).toFixed(0)}%</td>
              <td className="ev">
                {(s.evidence_ids || []).slice(0, 4).map((id) => {
                  const item = evidenceItem(evidence, id);
                  return item && item.url ? (
                    <a key={id} href={item.url} target="_blank" rel="noreferrer" title={item.quote || ""}>{id}</a>
                  ) : (
                    <code key={id}>{id}</code>
                  );
                })}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {v.what_would_make_go && v.what_would_make_go.length > 0 && (
        <>
          <h3>What would make it GO</h3>
          <ul>
            {v.what_would_make_go.map((w, i) => (
              <li key={i}>
                {w.change} → <b>{w.new_verdict}</b>
                {w.new_score !== null && w.new_score !== undefined ? ` (${w.new_score.toFixed(1)})` : ""}
              </li>
            ))}
          </ul>
        </>
      )}

      {v.sensitivity && (
        <p className="muted" data-testid="sensitivity">
          Sensitivity: {v.sensitivity.flipped} of {v.sensitivity.runs} perturbations change the verdict.
          {v.sensitivity.flips && v.sensitivity.flips.length > 0 &&
            " Flips: " + v.sensitivity.flips.slice(0, 3).map((f) => `${f.perturbation} → ${f.verdict}`).join("; ")}
        </p>
      )}
    </section>
  );
}
