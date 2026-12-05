import { useEffect, useRef } from "react";

const ICON = { state: "•", agent_start: "▶", agent_done: "✓", tool_call: "⚙", fallback: "↺", retry: "↻",
  approval_needed: "$", approval: "$", question: "?", answer: "↩", decision: "⚖", blocked: "✕", cache_hit: "⚡" };

// The step-by-step agent trace goes to the browser console (F12) for debugging; the page shows one status line.
export default function EventLog({ events, done = false }) {
  const logged = useRef(new Set());
  useEffect(() => {
    for (const e of events || []) {
      if (logged.current.has(e.seq)) continue;
      logged.current.add(e.seq);
      console.debug(`[run] ${ICON[e.type] || "·"} ${e.agent}: ${e.message}`, e);
    }
  }, [events]);
  if (done) return null;
  if (!events || events.length === 0) return <p className="muted">Waiting for the agents…</p>;
  const last = events[events.length - 1];
  return (
    <div className="events" data-testid="event-log">
      <p className="muted">Analysing your idea…</p>
      <p className="spend">Spent so far: ${Number(last.spend_usd || 0).toFixed(4)}</p>
    </div>
  );
}
