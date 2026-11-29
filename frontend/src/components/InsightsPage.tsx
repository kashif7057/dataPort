import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import { cx } from "../lib/cx";
import { fmtCount } from "../lib/format";
import { Badge, Icon, Spinner } from "./ui";

/* eslint-disable @typescript-eslint/no-explicit-any */
type Insights = any;

const USD_TO_INR = 84;

function dur(s: number | null | undefined) {
  if (s == null) return "—";
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}

function Tile({ label, value, hint, tone = "default" }: { label: string; value: ReactNode; hint?: string; tone?: "default" | "ok" | "orange" }) {
  return (
    <div className="card p-5">
      <div className="text-xs font-medium tracking-wide text-muted uppercase">{label}</div>
      <div className={cx("mt-2 text-3xl font-semibold tracking-tight tabular-nums",
        tone === "ok" && "text-ok", tone === "orange" && "text-orange-ink")}>{value}</div>
      {hint && <div className="mt-1 text-xs text-faint">{hint}</div>}
    </div>
  );
}

function Bars({ rows, label, value }: { rows: any[]; label: (r: any) => string; value: (r: any) => number }) {
  const max = Math.max(1, ...rows.map(value));
  return (
    <ul className="space-y-2.5">
      {rows.map((r) => (
        <li key={label(r)}>
          <div className="mb-1 flex justify-between text-sm"><span>{label(r)}</span><span className="tabular-nums text-muted">{fmtCount(value(r))}</span></div>
          <div className="h-2 rounded-full bg-raised"><div className="h-2 rounded-full bg-blue" style={{ width: `${(100 * value(r)) / max}%` }} /></div>
        </li>
      ))}
      {rows.length === 0 && <li className="text-sm text-faint">No data yet.</li>}
    </ul>
  );
}

/** Live success metrics from the vision doc (admin only). */
export function InsightsPage() {
  const [d, setD] = useState<Insights | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.insights().then(setD).catch((e) => setError(e.message)); }, []);

  if (error) return <p className="m-6 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">{error}</p>;
  if (!d) return <div className="grid h-full place-items-center text-muted"><Spinner /></div>;

  const { requests: r, assistant: a, llm, governance: g } = d;
  const perExtract = llm.cost_per_extract_usd;
  const statuses = Object.entries(r.by_status as Record<string, number>).map(([status, n]) => ({ status, n }));

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div>
        <h1 className="text-3xl font-semibold tracking-tight">Insights</h1>
        <p className="mt-1 text-muted">The success metrics from the project's vision, computed live from the database.</p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile label="Self-served" tone="ok"
          value={r.self_served_pct == null ? "—" : `${r.self_served_pct}%`}
          hint={`${r.self_served} of ${r.submitted} requests delivered without a ticket or approver`} />
        <Tile label="Median time to delivery" value={dur(r.median_delivery_s)}
          hint={`self-served: ${dur(r.median_self_served_s)} · vs days via the data team`} />
        <Tile label="Assistant first-try" value={a.first_try_pct == null ? "—" : `${a.first_try_pct}%`}
          hint={`${a.ready} built directly · ${a.clarify} needed clarification · ${a.answered} question${a.answered === 1 ? "" : "s"} answered`} />
        <Tile label="LLM cost per extract" tone="orange"
          value={perExtract == null ? "—" : `₹${(perExtract * USD_TO_INR).toFixed(2)}`}
          hint={perExtract == null ? "no assistant-built extracts yet" : `$${perExtract.toFixed(5)} · ${fmtCount(llm.calls)} calls in 30 days`} />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <section className="card p-5">
          <h3 className="mb-4 text-sm font-semibold">Requests by status</h3>
          <Bars rows={statuses} label={(x) => x.status.replace("_", " ")} value={(x) => x.n} />
        </section>
        <section className="card p-5">
          <h3 className="mb-4 text-sm font-semibold">Most requested datasets</h3>
          <Bars rows={d.top_datasets} label={(x) => x.name} value={(x) => x.n} />
        </section>
        <section className="card p-5">
          <h3 className="mb-4 flex items-center gap-2 text-sm font-semibold"><Icon name="shield" className="text-blue-light" />Governance</h3>
          <ul className="space-y-3 text-sm">
            <li className="flex justify-between"><span>Audit log integrity</span>
              {g.audit_chain_intact ? <Badge tone="ok"><Icon name="check" className="size-3" />Intact · {fmtCount(g.audit_rows)} entries</Badge>
                : <Badge tone="bad">Tampered at #{g.audit_broken_at}</Badge>}</li>
            <li className="flex justify-between"><span>Unsafe SQL blocked by validator</span>
              <Badge tone={g.validator_rejections ? "bad" : "ok"}>{g.validator_rejections}</Badge></li>
            <li className="flex justify-between"><span>Failed logins (7 days)</span><Badge tone={g.failed_logins_7d > 20 ? "warn" : "neutral"}>{g.failed_logins_7d}</Badge></li>
            <li className="flex justify-between"><span>Rows delivered</span><span className="tabular-nums">{fmtCount(r.rows_delivered)}</span></li>
            <li className="flex justify-between"><span>Downloads</span><span className="tabular-nums">{fmtCount(r.downloads)}</span></li>
          </ul>
        </section>
      </div>

      <section className="card p-5">
        <h3 className="mb-4 text-sm font-semibold">LLM usage by agent step (30 days)</h3>
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted"><tr><th className="pb-2">Step</th><th className="pb-2 text-right">Calls</th><th className="pb-2 text-right">Avg latency</th><th className="pb-2 text-right">Cost</th></tr></thead>
          <tbody>
            {llm.by_node.map((n: any) => (
              <tr key={n.node} className="border-t border-line/70">
                <td className="py-2 font-mono text-xs">{n.node}</td>
                <td className="py-2 text-right tabular-nums">{fmtCount(n.calls)}</td>
                <td className="py-2 text-right tabular-nums">{(n.avg_latency_ms / 1000).toFixed(1)} s</td>
                <td className="py-2 text-right tabular-nums">₹{(n.cost_usd * USD_TO_INR).toFixed(2)}</td>
              </tr>
            ))}
            {llm.by_node.length === 0 && <tr><td colSpan={4} className="py-3 text-faint">No assistant calls in the last 30 days.</td></tr>}
          </tbody>
        </table>
        <p className="mt-3 text-xs text-faint">{fmtCount(llm.tokens)} tokens · median latency {(llm.median_latency_ms / 1000).toFixed(1)} s · ₹ at {USD_TO_INR}/USD</p>
      </section>

      {d.recent_failures.length > 0 && (
        <section className="card p-5">
          <h3 className="mb-3 text-sm font-semibold">Recent failures</h3>
          <ul className="space-y-1 text-sm">{d.recent_failures.map((f: any) => (
            <li key={f.request_no}><span className="font-mono text-blue-light">DP-{String(f.request_no).padStart(6, "0")}</span> <span className="text-muted">{f.error_message}</span></li>
          ))}</ul>
        </section>
      )}
    </div>
  );
}
