import { useState } from "react";
import VerdictCard from "../components/VerdictCard.jsx";
import useRun from "../useRun.js";
import RunPanel from "./RunPanel.jsx";

export default function Validate({ onOpenIdea }) {
  const [idea, setIdea] = useState("");
  const r = useRun();
  const result = r.run && r.run.state === "DONE" ? r.run.result : null;

  return (
    <div>
      <form
        className="card"
        onSubmit={(e) => {
          e.preventDefault();
          r.start("/api/validate", { idea });
        }}
      >
        <h2>Validate my idea</h2>
        <textarea
          rows={5}
          placeholder="Describe the idea: who has the problem, what they do today, what you would build."
          value={idea}
          onChange={(e) => setIdea(e.target.value)}
          minLength={10}
          required
        />
        <button disabled={r.busy || idea.trim().length < 10} type="submit">Get a verdict</button>
      </form>
      <RunPanel r={r} />
      {result && (
        <>
          <VerdictCard verdict={result.verdict} evidence={result.evidence} cacheHit={!!r.run.cache_hit} />
          {r.run.idea_id && (
            <button className="link" onClick={() => onOpenIdea(r.run.idea_id)}>
              Challenge it, try a what-if, or see history →
            </button>
          )}
        </>
      )}
    </div>
  );
}
