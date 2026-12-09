import { useState } from "react";
import { getToken, setToken } from "./api.js";
import Discover from "./pages/Discover.jsx";
import History from "./pages/History.jsx";
import IdeaDetail from "./pages/IdeaDetail.jsx";
import Login from "./pages/Login.jsx";
import Profile from "./pages/Profile.jsx";
import Validate from "./pages/Validate.jsx";

const TABS = [
  ["validate", "Validate"],
  ["discover", "Discover"],
  ["history", "History"],
  ["profile", "Profile"],
];

export default function App() {
  const [authed, setAuthed] = useState(!!getToken());
  const [tab, setTab] = useState("validate");
  const [ideaId, setIdeaId] = useState(null);
  const open = (id) => {
    setIdeaId(id);
    setTab("idea");
  };

  if (!authed) {
    return (
      <main>
        <h1>Idea Generator · Go / No-Go</h1>
        <Login onLogin={() => setAuthed(true)} />
      </main>
    );
  }
  return (
    <main>
      <nav>
        <h1>Go / No-Go</h1>
        {TABS.map(([k, label]) => (
          <button key={k} className={tab === k ? "active" : "secondary"} onClick={() => setTab(k)}>{label}</button>
        ))}
        <button className="link" onClick={() => { setToken(null); setAuthed(false); }}>Sign out</button>
      </nav>
      {tab === "validate" && <Validate onOpenIdea={open} />}
      {tab === "discover" && <Discover onOpenIdea={open} />}
      {tab === "history" && <History onOpenIdea={open} />}
      {tab === "profile" && <Profile />}
      {tab === "idea" && ideaId && <IdeaDetail ideaId={ideaId} />}
    </main>
  );
}
