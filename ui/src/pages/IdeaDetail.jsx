import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import CompareTable from "../components/CompareTable.jsx";
import VerdictCard, { dimName } from "../components/VerdictCard.jsx";

const DIMS = ["demand_pain", "competition", "differentiation", "feasibility", "risk", "learning"];

export default function IdeaDetail({ ideaId }) {
  const [idea, setIdea] = useState(null);
  const [sel, setSel] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [challenge, setChallenge] = useState({ dimension: "demand_pain", claim: "" });
  const [challengeOut, setChallengeOut] = useState(null);
  const [whatif, setWhatif] = useState({ dimension: "", score: 3, hours: "", noRisk: false });
  const [cmp, setCmp] = useState(null);

  const load = useCallback(async () => {
    const d = await api(`/api/ideas/${ideaId}`);
    setIdea(d);
    const withVerdict = d.versions.filter((v) => v.verdict);
    setSel(withVerdict.length ? withVerdict[withVerdict.length - 1].version : null);
    return d;
  }, [ideaId]);

  useEffect(() => {
    load().catch((e) => setError(e.message));
  }, [load]);

  async function run(fn) {
    setBusy(true);
    setError("");
    try {
      await fn();
      const d = await load();
      const vs = d.versions.filter((v) => v.verdict);
      if (vs.length >= 2) {
        setCmp(await api(`/api/ideas/${ideaId}/compare?a=${vs[vs.length - 2].version}&b=${vs[vs.length - 1].version}`));
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!idea) return <p className="muted">{error || "Loading…"}</p>;
  const current = idea.versions.find((v) => v.version === sel);

  return (
    <div>
      <h2>{idea.title}</h2>
      <div className="versions">
        {idea.versions.map((v) => (
          <button key={v.version} className={v.version === sel ? "" : "secondary"} disabled={!v.verdict}
            onClick={() => setSel(v.version)} title={v.change || "original"}>
            v{v.version} {v.verdict ? v.verdict.verdict : "…"}
          </button>
        ))}
      </div>
      {current && current.change && <p className="muted">v{current.version}: {current.change}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {current && current.verdict && <VerdictCard verdict={current.verdict} />}
      {cmp && <CompareTable data={cmp} />}

      {current && current.verdict && (
        <div className="row tools">
          <form className="card" onSubmit={(e) => {
            e.preventDefault();
            run(async () => setChallengeOut(await api(`/api/ideas/${ideaId}/challenge`, { method: "POST", body: challenge })));
          }}>
            <h3>Challenge a score</h3>
            <select value={challenge.dimension} onChange={(e) => setChallenge({ ...challenge, dimension: e.target.value })}>
              {DIMS.map((d) => <option key={d} value={d}>{dimName(d)}</option>)}
            </select>
            <input placeholder="The claim you doubt (optional)" value={challenge.claim}
              onChange={(e) => setChallenge({ ...challenge, claim: e.target.value })} />
            <button disabled={busy} type="submit">Challenge</button>
            {challengeOut && (
              <div className="muted" data-testid="challenge-out">
                <p>Outcome: <b>{challengeOut.claim.outcome}</b>. {challengeOut.objections.filter((o) => o.accepted).length} objection(s) accepted.</p>
                <ul>{challengeOut.objections.map((o, i) => <li key={i}>{o.accepted ? "✓" : "✕"} {o.text}</li>)}</ul>
              </div>
            )}
          </form>

          <form className="card" onSubmit={(e) => {
            e.preventDefault();
            const body = { score_changes: whatif.dimension ? { [whatif.dimension]: Number(whatif.score) } : {},
              remove_risk_blockers: whatif.noRisk };
            if (whatif.hours !== "") body.estimated_hours = Number(whatif.hours);
            run(() => api(`/api/ideas/${ideaId}/whatif`, { method: "POST", body }));
          }}>
            <h3>What if…</h3>
            <select value={whatif.dimension} onChange={(e) => setWhatif({ ...whatif, dimension: e.target.value })}>
              <option value="">(no score change)</option>
              {DIMS.map((d) => <option key={d} value={d}>{dimName(d)}</option>)}
            </select>
            {whatif.dimension && (
              <label className="inline">to {whatif.score}
                <input type="range" min="0" max="5" step="0.5" value={whatif.score}
                  onChange={(e) => setWhatif({ ...whatif, score: e.target.value })} />
              </label>
            )}
            <input type="number" min="0" placeholder="Estimated hours (optional)" value={whatif.hours}
              onChange={(e) => setWhatif({ ...whatif, hours: e.target.value })} />
            <label className="inline"><input type="checkbox" checked={whatif.noRisk}
              onChange={(e) => setWhatif({ ...whatif, noRisk: e.target.checked })} /> Remove risk blockers</label>
            <button disabled={busy} type="submit">Create next version</button>
          </form>
        </div>
      )}

      {idea.conversation.length > 0 && (
        <details>
          <summary>Conversation ({idea.conversation.length})</summary>
          <ul>{idea.conversation.map((t, i) => <li key={i}>{t.role}: {t.kind} {t.verdict || t.change || t.outcome || ""}</li>)}</ul>
        </details>
      )}
    </div>
  );
}
