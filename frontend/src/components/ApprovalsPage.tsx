import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { ExtractRequest } from "../api/types";
import { fmtCount } from "../lib/format";
import { when } from "./RequestsPage";
import { SqlView } from "./ReviewPanel";
import { Badge, Button, Icon, Spinner } from "./ui";

/** Approver queue: requests from others in my domains that need a second pair of eyes. */
export function ApprovalsPage({ onChanged }: { onChanged: () => void }) {
  const [items, setItems] = useState<ExtractRequest[] | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const load = useCallback(() => api.approvals().then(setItems).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  async function decide(r: ExtractRequest, approve: boolean) {
    const note = (notes[r.request_id] ?? "").trim();
    if (!approve && note.length < 3) {
      setError("Add a short note explaining the rejection.");
      return;
    }
    setBusy(r.request_id);
    setError(null);
    try {
      await (approve ? api.approve(r.request_id, note) : api.reject(r.request_id, note));
      setDone(`${r.reference} ${approve ? "approved" : "rejected"}. ${r.requester_name} has been notified.`);
      await load();
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-6">
      <div>
        <h1 className="text-3xl font-semibold tracking-tight">Approvals</h1>
        <p className="mt-1 text-muted">Large, restricted or personal-data extracts need a second person. You can't approve your own requests.</p>
      </div>
      {done && <p className="rounded-lg border border-ok/30 bg-ok/10 px-3 py-2 text-sm text-ok">{done}</p>}
      {error && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">{error}</p>}
      {items === null && <div className="grid place-items-center py-16 text-muted"><Spinner /></div>}
      {items?.length === 0 && <div className="card px-6 py-16 text-center text-muted">Nothing waiting for you. 🎉</div>}

      {items?.map((r) => (
        <article key={r.request_id} className="card overflow-hidden">
          <div className="glow flex flex-wrap items-start justify-between gap-3 border-b border-line p-5">
            <div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm text-blue-light">{r.reference}</span>
                <Badge tone="orange">Waiting for approval</Badge>
              </div>
              <h3 className="mt-2 text-lg font-semibold">{r.nl_query || r.dataset_name}</h3>
              <p className="text-sm text-muted">
                {r.requester_name} · {r.requester_email} · {when(r.created_at)} · {r.dataset_name} · ~{fmtCount(r.estimated_rows)} rows
              </p>
            </div>
          </div>
          <div className="space-y-4 p-5">
            <div className="rounded-xl border border-orange/30 bg-orange/[0.07] p-3 text-sm">
              <p className="font-medium text-orange-ink">Why it needs approval</p>
              <ul className="mt-1 list-disc pl-5 text-xs text-fg/80">{r.approval_reasons.map((x) => <li key={x}>{x}</li>)}</ul>
            </div>
            {r.generated_sql && <SqlView sql={r.generated_sql} />}
            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-[260px] flex-1">
                <label className="label">Note to requester</label>
                <input className="field" placeholder="Optional for approval, required for rejection"
                  value={notes[r.request_id] ?? ""} onChange={(e) => setNotes({ ...notes, [r.request_id]: e.target.value })} />
              </div>
              <Button disabled={busy === r.request_id} onClick={() => decide(r, false)}><Icon name="x" />Reject</Button>
              <Button variant="accent" disabled={busy === r.request_id} onClick={() => decide(r, true)}>
                {busy === r.request_id ? <Spinner /> : <Icon name="check" />} Approve
              </Button>
            </div>
          </div>
        </article>
      ))}
    </div>
  );
}
