import ApprovalPrompt from "../components/ApprovalPrompt.jsx";
import EventLog from "../components/EventLog.jsx";
import Questions from "../components/Questions.jsx";

// Shared live view for a running validate or discover run.
export default function RunPanel({ r }) {
  const { run, events, error, busy } = r;
  if (!run && !error) return null;
  return (
    <div className="run">
      {error && <p className="error" role="alert">{error}</p>}
      {run && run.state !== "DONE" && <p className="state">State: {run.state}</p>}
      {run && run.state === "FAILED" && <p className="error">The run failed: {run.error}</p>}
      {run && <Questions key={run.run_id + (run.questions || []).join()} questions={run.questions} onSubmit={r.answer} busy={busy} />}
      {run && <ApprovalPrompt approval={run.approval} onDecide={r.approve} busy={busy} />}
      {run && !run.cache_hit && <EventLog events={events} />}
    </div>
  );
}
