export default function ApprovalPrompt({ approval, onDecide, busy }) {
  if (!approval) return null;
  return (
    <div className="approval" role="dialog" aria-label="approval needed">
      <h3>Approval needed</h3>
      <p>
        The next step (<b>{approval.action}</b>) costs about <b>${Number(approval.estimated_cost_usd).toFixed(3)}</b>.
        Spent so far ${Number(approval.spent_usd || 0).toFixed(3)} of a ${Number(approval.budget_usd || 0).toFixed(2)} budget.
      </p>
      {approval.reason && <p className="muted">{approval.reason}</p>}
      <button disabled={busy} onClick={() => onDecide(true)}>Approve</button>{" "}
      <button disabled={busy} className="secondary" onClick={() => onDecide(false)}>Decline</button>
    </div>
  );
}
