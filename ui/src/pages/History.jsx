import { useEffect, useState } from "react";
import { api } from "../api.js";

export default function History({ onOpenIdea }) {
  const [ideas, setIdeas] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api("/api/ideas").then(setIdeas).catch((e) => setError(e.message));
  }, []);
  if (error) return <p className="error">{error}</p>;
  if (!ideas) return <p className="muted">Loading…</p>;
  if (ideas.length === 0) return <p className="muted">No ideas yet. Validate one or discover some.</p>;
  return (
    <table className="card history">
      <thead><tr><th>Idea</th><th>Source</th><th>Latest</th><th>Score</th><th /></tr></thead>
      <tbody>
        {ideas.map((i) => (
          <tr key={i.id}>
            <td>{i.title}</td>
            <td>{i.source}</td>
            <td>{i.latest ? `v${i.latest.version} ${i.latest.verdict}` : "running"}</td>
            <td>{i.latest && i.latest.score !== null ? i.latest.score.toFixed(1) : "–"}</td>
            <td><button className="link" onClick={() => onOpenIdea(i.id)}>Open</button></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
