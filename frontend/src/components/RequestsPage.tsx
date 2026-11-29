import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { DataRequest, ExtractRequest, RequestStatus, User } from "../api/types";
import { cx } from "../lib/cx";
import { fmtCount } from "../lib/format";
import { MyDataRequests, NewDataRequestModal } from "./DataRequests";
import { SqlView } from "./ReviewPanel";
import { Badge, Button, Icon, Spinner } from "./ui";

export const STATUS: Record<RequestStatus, { label: string; tone: "neutral" | "blue" | "orange" | "ok" | "warn" | "bad" }> = {
  pending_approval: { label: "Waiting for approval", tone: "orange" },
  approved: { label: "Approved", tone: "blue" },
  queued: { label: "Queued", tone: "blue" },
  running: { label: "Running", tone: "blue" },
  completed: { label: "Ready", tone: "ok" },
  failed: { label: "Failed", tone: "bad" },
  rejected: { label: "Rejected", tone: "bad" },
  expired: { label: "Expired", tone: "neutral" },
  draft: { label: "Draft", tone: "neutral" },
  confirmed: { label: "Confirmed", tone: "neutral" },
};
const ACTIVE: RequestStatus[] = ["pending_approval", "queued", "running"];

export const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";

function fileSize(b: number | null) {
  if (!b) return "";
  return b > 1_048_576 ? `${(b / 1_048_576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`;
}

export function RequestsPage({ highlight, user }: { highlight: string | null; user: User }) {
  const [items, setItems] = useState<ExtractRequest[] | null>(null);
  const [dataRequests, setDataRequests] = useState<DataRequest[]>([]);
  const [asking, setAsking] = useState(false);
  const loadDataRequests = useCallback(() => api.myDataRequests().then(setDataRequests).catch(() => {}), []);
  useEffect(() => { loadDataRequests(); }, [loadDataRequests]);
  const [open, setOpen] = useState<string | null>(highlight);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api.myRequests().then(setItems).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  // poll while something is in flight
  const active = items?.some((r) => ACTIVE.includes(r.status));
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [active, load]);

  async function act(id: string, fn: () => Promise<unknown>) {
    setBusy(id);
    setError(null);
    try { await fn(); await load(); } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(null); }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">My requests</h1>
          <p className="mt-1 text-sm text-muted sm:text-base">Extracts run in the background. You'll also get an email when each one is ready.</p>
        </div>
        <div className="flex gap-2">
          <Button variant="ghost" onClick={() => { load(); loadDataRequests(); }}><Icon name="refresh" />Refresh</Button>
          <Button onClick={() => setAsking(true)}><Icon name="plus" />Request new data</Button>
        </div>
      </div>
      {asking && <NewDataRequestModal domains={user.domains} onClose={() => setAsking(false)} onCreated={() => loadDataRequests()} />}
      {error && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">{error}</p>}
      {items === null && <div className="grid place-items-center py-16 text-muted"><Spinner /></div>}
      {items?.length === 0 && (
        <div className="card px-6 py-16 text-center text-muted">No requests yet. Build one in the workspace or ask the assistant.</div>
      )}

      <div className="space-y-3">
        {items?.map((r) => {
          const s = STATUS[r.status];
          const isOpen = open === r.request_id;
          return (
            <article key={r.request_id}
              className={cx("card overflow-hidden transition", highlight === r.request_id && "ring-2 ring-blue/60")}>
              <div className="flex flex-wrap items-center gap-x-5 gap-y-2 p-4 sm:p-5">
                <button className="flex min-w-0 flex-1 flex-wrap items-center gap-x-5 gap-y-2 text-left"
                  onClick={() => setOpen(isOpen ? null : r.request_id)} aria-expanded={isOpen}>
                  <div className="min-w-[120px]">
                    <div className="font-mono text-sm text-blue-light">{r.reference}</div>
                    <div className="text-xs text-faint">{when(r.created_at)}</div>
                  </div>
                  <div className="min-w-[200px] flex-1">
                    <div className="truncate font-medium">{r.nl_query || r.dataset_name}</div>
                    <div className="text-xs text-muted">{r.dataset_name}{r.row_count != null ? ` · ${fmtCount(r.row_count)} rows` : r.estimated_rows != null ? ` · ~${fmtCount(r.estimated_rows)} rows` : ""}</div>
                  </div>
                  <Badge tone={s.tone} className="px-2 py-1 text-xs">
                    {(r.status === "running" || r.status === "queued") && <Spinner className="size-3" />}{s.label}
                  </Badge>
                </button>
                {r.can_download && (
                  <Button variant="accent" className="w-full py-1.5 sm:w-auto" disabled={busy === r.request_id}
                    onClick={() => act(r.request_id, () => api.download(r.request_id, `${r.reference}.csv`))}>
                    {busy === r.request_id ? <Spinner /> : <Icon name="download" />} Download CSV
                  </Button>
                )}
              </div>

              {isOpen && (
                <div className="space-y-4 border-t border-line p-4 text-sm sm:p-5">
                  <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                    <div><dt className="text-xs text-faint">Status</dt><dd>{s.label}</dd></div>
                    <div><dt className="text-xs text-faint">Approval</dt><dd>{r.needs_approval ? (r.approver_name ? `${r.status === "rejected" ? "Rejected" : "Approved"} by ${r.approver_name}` : "Pending") : "Self-approved"}</dd></div>
                    <div><dt className="text-xs text-faint">File</dt><dd>{r.file_size_bytes ? `${fileSize(r.file_size_bytes)} · downloaded ${r.download_count}×` : "—"}</dd></div>
                    <div><dt className="text-xs text-faint">Link expires</dt><dd>{when(r.download_expires_at)}</dd></div>
                  </dl>
                  {r.approval_reasons.length > 0 && (
                    <p className="text-xs text-orange-ink">Needed approval: {r.approval_reasons.join("; ")}</p>
                  )}
                  {r.rejection_note && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-bad">Note: {r.rejection_note}</p>}
                  {r.error_message && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-bad">{r.error_message}</p>}
                  {r.generated_sql && <SqlView sql={r.generated_sql} />}
                  {(r.status === "pending_approval" || r.status === "queued") && (
                    <Button disabled={busy === r.request_id} onClick={() => act(r.request_id, () => api.cancel(r.request_id))}>Cancel request</Button>
                  )}
                </div>
              )}
            </article>
          );
        })}
      </div>
      <MyDataRequests items={dataRequests} />
    </div>
  );
}
