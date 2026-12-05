import { useEffect, useState } from "react";
import { api } from "../api.js";

const list = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);

export default function Profile() {
  const [p, setP] = useState(null);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    api("/api/profile").then(setP).catch((e) => setMsg(e.message));
  }, []);
  if (!p) return <p className="muted">{msg || "Loading profile…"}</p>;

  const set = (k) => (e) => setP({ ...p, [k]: e.target.value });

  async function save(e) {
    e.preventDefault();
    try {
      const body = {
        skills: typeof p.skills === "string" ? list(p.skills) : p.skills,
        interests: typeof p.interests === "string" ? list(p.interests) : p.interests,
        hours_per_week: Number(p.hours_per_week),
        weeks_available: Number(p.weeks_available),
        team_size: Number(p.team_size),
        compute: p.compute,
        goal: p.goal,
      };
      const r = await api("/api/profile", { method: "PUT", body });
      setP(r);
      setMsg(`Saved (profile v${r.version}). Verdicts are scored against this profile.`);
    } catch (err) {
      setMsg(err.message);
    }
  }

  const show = (v) => (Array.isArray(v) ? v.join(", ") : v);
  return (
    <form className="card" onSubmit={save}>
      <h2>Your profile <span className="muted">v{p.version}</span></h2>
      <label>Skills (comma separated)<input value={show(p.skills)} onChange={set("skills")} /></label>
      <label>Interests (comma separated)<input value={show(p.interests)} onChange={set("interests")} /></label>
      <div className="row">
        <label>Hours / week<input type="number" min="1" max="80" value={p.hours_per_week} onChange={set("hours_per_week")} /></label>
        <label>Weeks<input type="number" min="1" max="52" value={p.weeks_available} onChange={set("weeks_available")} /></label>
        <label>Team size<input type="number" min="1" max="6" value={p.team_size} onChange={set("team_size")} /></label>
      </div>
      <div className="row">
        <label>
          Compute
          <select value={p.compute} onChange={set("compute")}>
            <option value="laptop">Laptop</option>
            <option value="free_gpu">Free GPU (Colab/Kaggle)</option>
            <option value="paid">Paid cloud</option>
          </select>
        </label>
        <label>
          Goal
          <select value={p.goal} onChange={set("goal")}>
            <option value="portfolio">Portfolio</option>
            <option value="course_project">Course project</option>
            <option value="startup">Startup</option>
          </select>
        </label>
      </div>
      <button type="submit">Save profile</button>
      {msg && <p className="muted" role="status">{msg}</p>}
    </form>
  );
}
