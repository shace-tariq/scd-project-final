import { useState } from "react";
import useRun from "../useRun.js";
import RunPanel from "./RunPanel.jsx";

export default function Discover({ onOpenIdea }) {
  const [wish, setWish] = useState("");
  const [n, setN] = useState(4);
  const r = useRun();
  const ideas = r.run && r.run.state === "DONE" && r.run.result ? r.run.result.ideas || [] : null;

  return (
    <div>
      <form
        className="card"
        onSubmit={(e) => {
          e.preventDefault();
          r.start("/api/discover", { wish, n_ideas: Number(n) });
        }}
      >
        <h2>Find me an idea</h2>
        <p className="muted">Ideas come from gaps in real complaints, matched to your profile, and each gets a verdict.</p>
        <input placeholder="Optional: what kind of idea? (e.g. something for students)" value={wish}
          onChange={(e) => setWish(e.target.value)} />
        <label className="inline">How many<input type="number" min="1" max="8" value={n} onChange={(e) => setN(e.target.value)} /></label>
        <button disabled={r.busy} type="submit">Discover</button>
      </form>
      <RunPanel r={r} />
      {ideas && ideas.length === 0 && <p className="muted">No idea survived the debate. Try a broader wish.</p>}
      {ideas && ideas.length > 0 && (
        <ol className="ideas">
          {ideas.map((i) => (
            <li key={i.idea_id || i.title} className="card">
              <h3>
                {i.title} <span className={`pill v-${(i.verdict?.verdict || "").replace(/[^A-Z]/g, "").toLowerCase()}`}>{i.verdict?.verdict}</span>
              </h3>
              <p>{i.pitch}</p>
              {i.reason && <p className="muted">{i.reason}</p>}
              {i.idea_id && <button className="link" onClick={() => onOpenIdea(i.idea_id)}>Open →</button>}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
