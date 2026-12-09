import { dimName } from "./VerdictCard.jsx";

const fmt = (x) => (x === null || x === undefined ? "–" : Number(x).toFixed(1));

export default function CompareTable({ data }) {
  if (!data) return null;
  return (
    <div className="compare" data-testid="compare">
      <p>
        v{data.a.version} <b>{data.a.verdict}</b> ({fmt(data.a.score)}) → v{data.b.version} <b>{data.b.verdict}</b> (
        {fmt(data.b.score)}){data.verdict_changed ? " — verdict changed" : ""}
      </p>
      {data.b.change && <p className="muted">Change: {data.b.change}</p>}
      <table>
        <thead><tr><th>Dimension</th><th>v{data.a.version}</th><th>v{data.b.version}</th><th>Δ</th></tr></thead>
        <tbody>
          {data.dimensions.map((d) => (
            <tr key={d.dimension}>
              <td>{dimName(d.dimension)}</td>
              <td>{fmt(d.a)}</td>
              <td>{fmt(d.b)}</td>
              <td className={d.delta > 0 ? "up" : d.delta < 0 ? "down" : ""}>
                {d.delta === null ? "–" : (d.delta > 0 ? "+" : "") + d.delta.toFixed(1)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
