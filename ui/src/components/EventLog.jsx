// The step-by-step agent trace is logged to the browser console (F12) in useRun.js; the page shows one status line.
export default function EventLog({ events, done = false }) {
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
