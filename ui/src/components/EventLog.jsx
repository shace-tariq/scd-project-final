const ICON = { state: "•", agent_start: "▶", agent_done: "✓", tool_call: "⚙", fallback: "↺", retry: "↻",
  approval_needed: "$", approval: "$", question: "?", answer: "↩", decision: "⚖", blocked: "✕", cache_hit: "⚡" };

export default function EventLog({ events }) {
  if (!events || events.length === 0) return <p className="muted">Waiting for the agents…</p>;
  const last = events[events.length - 1];
  return (
    <div className="events" data-testid="event-log">
      <p className="spend">Spent so far: ${Number(last.spend_usd || 0).toFixed(4)}</p>
      <ol>
        {events.map((e) => (
          <li key={e.seq} className={`ev-${e.type}`}>
            <span className="icon">{ICON[e.type] || "·"}</span>
            <span className="agent">{e.agent}</span>
            <span className="msg">{e.message}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}
