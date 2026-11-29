import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { AdminUser, DataRequest, DataRequestStatus, RowPolicy, Visibility } from "../../api/types";
import { cx } from "../../lib/cx";
import { fmtCount, relativeTime } from "../../lib/format";
import { DR_STATUS, KindBadge, shortDate } from "../DataRequests";
import { Badge, Button, Icon, Spinner } from "../ui";

function DataRequestCard({ r, onSaved }: { r: DataRequest; onSaved: () => void }) {
  const [status, setStatus] = useState<DataRequestStatus>(r.status);
  const [note, setNote] = useState(r.admin_note ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dirty = status !== r.status || note !== (r.admin_note ?? "");

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.updateDataRequest(r.dataset_request_id, status, note.trim() || null);
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="card p-4 sm:p-5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-mono text-sm text-blue-light">#{r.dataset_request_id}</span>
        <h3 className="min-w-0 flex-1 font-semibold">{r.title}</h3>
        <KindBadge r={r} />
        <Badge tone={DR_STATUS[r.status].tone} className="px-2 py-1 text-xs">{DR_STATUS[r.status].label}</Badge>
      </div>
      <p className="mt-1 text-xs text-faint">
        {r.requester_name} · {r.requester_email} · {r.domain_name ?? "Any area"} · {shortDate(r.created_at)}
      </p>
      <p className="mt-3 whitespace-pre-wrap text-sm text-fg/85">{r.description}</p>
      {(r.example_columns || r.justification) && (
        <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
          {r.example_columns && <div><dt className="text-xs text-faint">Expected columns</dt><dd className="text-muted">{r.example_columns}</dd></div>}
          {r.justification && <div><dt className="text-xs text-faint">Why</dt><dd className="text-muted">{r.justification}</dd></div>}
        </dl>
      )}
      <div className="mt-4 grid gap-3 border-t border-line pt-4 sm:grid-cols-[180px_1fr_auto] sm:items-start">
        <select className="field" value={status} onChange={(e) => setStatus(e.target.value as DataRequestStatus)} aria-label="Status">
          {(Object.keys(DR_STATUS) as DataRequestStatus[]).map((s) => <option key={s} value={s}>{DR_STATUS[s].label}</option>)}
        </select>
        <textarea className="field min-h-10" rows={1} value={note} onChange={(e) => setNote(e.target.value)}
          placeholder={status === "declined" ? "Required: why it's declined" : "Note to the requester (emailed on status change)"} />
        <Button variant="primary" onClick={save} disabled={busy || !dirty}>{busy ? <Spinner /> : <Icon name="check" />} Update</Button>
      </div>
      {error && <p className="mt-2 text-sm text-bad">{error}</p>}
      {r.kind === "column" && r.status !== "done" && r.status !== "declined" && (
        <p className="mt-3 rounded-lg border border-line bg-raised/60 px-3 py-2 text-xs text-muted">
          To add it: a migration adds the column to <span className="font-mono">warehouse.{r.dataset_code}</span>, then an entry in
          <span className="font-mono"> catalog.yaml</span> and <span className="font-mono">python -m dbtools.load_catalog</span> (the loader refuses a mismatch).
        </p>
      )}
      {r.handled_by_name && <p className="mt-2 text-[11px] text-faint">Last handled by {r.handled_by_name} · {relativeTime(r.updated_at)}</p>}
    </article>
  );
}

/** Admin: triage requests for datasets that aren't in the catalog yet. */
export function DataRequestsAdmin({ onChanged }: { onChanged?: () => void }) {
  const [items, setItems] = useState<DataRequest[] | null>(null);
  const [filter, setFilter] = useState<"active" | "all">("active");
  const load = useCallback(() => api.allDataRequests().then((x) => { setItems(x); onChanged?.(); }).catch(() => setItems([])), [onChanged]);
  useEffect(() => { load(); }, [load]);
  const shown = (items ?? []).filter((r) => filter === "all" || r.status === "open" || r.status === "in_progress");

  return (
    <div className="mx-auto max-w-4xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Data requests</h1>
          <p className="mt-1 text-sm text-muted sm:text-base">Users asking for data that isn't in the catalog. Status changes are emailed to the requester.</p>
        </div>
        <div className="flex rounded-xl border border-line p-1">
          {(["active", "all"] as const).map((f) => (
            <button key={f} onClick={() => setFilter(f)}
              className={cx("rounded-lg px-3 py-1 text-sm capitalize", filter === f ? "bg-raised text-fg" : "text-muted hover:text-fg")}>{f}</button>
          ))}
        </div>
      </div>
      {items === null ? <div className="grid place-items-center py-16"><Spinner /></div>
        : shown.length === 0 ? <div className="card px-6 py-16 text-center text-muted">Nothing to triage. Users can ask from <span className="text-fg">My requests → Request new data</span>.</div>
        : shown.map((r) => <DataRequestCard key={r.dataset_request_id + r.updated_at} r={r} onSaved={load} />)}
    </div>
  );
}

function PolicyItem({ p }: { p: RowPolicy }) {
  const [all, setAll] = useState(false);
  const vals = all ? p.allowed_values : p.allowed_values.slice(0, 6);
  return (
    <li className="rounded-lg border border-line bg-raised/40 px-3 py-2">
      <div className="text-sm"><span className="font-medium">{p.dataset_name}</span> <span className="text-muted">· {p.description}</span></div>
      <div className="mt-1 text-xs text-muted">
        <span className="font-mono text-fg/80">{p.column_name ?? p.column}</span> is one of{" "}
        {vals.map((v) => <span key={v} className="mr-1 mb-1 inline-block rounded bg-surface px-1.5 py-0.5 font-mono text-[11px] text-fg/85">{v}</span>)}
        {p.allowed_values.length > 6 && (
          <button className="text-blue-light hover:underline" onClick={() => setAll(!all)}>
            {all ? "show less" : `+${p.allowed_values.length - 6} more`}
          </button>
        )}
      </div>
    </li>
  );
}

/** Rows each dataset shows this user, compiled with their real policy (counts only). */
function AccessCheck({ user }: { user: AdminUser }) {
  const [rows, setRows] = useState<Visibility[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run() {
    setBusy(true);
    setError(null);
    try { setRows(await api.userVisibility(user.user_id)); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  }
  if (!rows)
    return (
      <div className="mt-4 flex items-center gap-3">
        <Button variant="ghost" className="px-3 py-1.5 text-xs" onClick={run} disabled={busy}>{busy ? <Spinner /> : <Icon name="filter" />} Check rows visible</Button>
        {error && <span className="text-xs text-bad">{error}</span>}
      </div>
    );
  return (
    <div className="mt-4 space-y-2">
      <div className="flex items-center justify-between">
        <div className="label mb-0">Rows visible</div>
        <span className="text-[11px] text-faint">counts only, same compiler as their extracts</span>
      </div>
      {rows.map((r) => {
        const pct = r.visible != null && r.total ? Math.round((r.visible / r.total) * 100) : null;
        return (
          <div key={r.dataset} className="text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className={cx(r.filtered ? "text-fg" : "text-muted")}>{r.dataset_name}</span>
              <span className={cx("font-mono", r.filtered ? "text-orange-ink" : "text-muted")}>
                {r.visible == null ? "timed out" : `${fmtCount(r.visible)} of ${fmtCount(r.total ?? 0)}`}{pct != null && r.filtered ? ` · ${pct}%` : r.filtered ? "" : " · all"}
              </span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-raised">
              <div className={cx("h-full rounded-full transition-all", r.filtered ? "bg-orange" : "bg-blue/40")} style={{ width: `${pct ?? 0}%` }} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** Admin: who can see what. Read-only: access is provisioned as code (dbtools/seed_users.py). */
export function UsersPage() {
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  useEffect(() => { api.adminUsers().then(setUsers).catch(() => setUsers([])); }, []);
  const tone = { admin: "orange", approver: "blue", analyst: "neutral" } as const;

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-4 sm:p-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Users & access</h1>
        <p className="mt-1 text-sm text-muted sm:text-base">Domains, personal-data grants and row-level policies with their exact values. Provisioned as code in <span className="font-mono text-xs">dbtools/seed_users.py</span>.</p>
      </div>
      {users === null ? <div className="grid place-items-center py-16"><Spinner /></div> : (
        <div className="grid items-start gap-3 md:grid-cols-2">
          {users.map((u) => (
            <article key={u.user_id} className="card p-4 sm:p-5">
              <div className="flex items-start gap-3">
                <span className="grid size-9 shrink-0 place-items-center rounded-full bg-blue/15 text-sm font-semibold text-blue-light">
                  {u.full_name.split(" ").map((p) => p[0]).join("").slice(0, 2)}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-semibold">{u.full_name}</span>
                    <Badge tone={tone[u.role]}>{u.role}</Badge>
                    {!u.is_active && <Badge tone="bad">inactive</Badge>}
                  </div>
                  <div className="truncate text-xs text-muted">{u.email}</div>
                </div>
              </div>
              <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
                <div><dt className="text-xs text-faint">Domains</dt><dd>{u.domains.join(", ") || "—"}</dd></div>
                <div><dt className="text-xs text-faint">Unmasked personal data</dt>
                  <dd>{u.role === "approver" ? `Own domains${u.pii_datasets.length ? ` (granted: ${u.pii_datasets.join(", ")})` : ""}` : u.pii_datasets.join(", ") || "None"}</dd></div>
                <div><dt className="text-xs text-faint">Last sign-in</dt><dd>{u.last_login ? relativeTime(u.last_login) : "Never"}</dd></div>
                <div><dt className="text-xs text-faint">Extracts</dt><dd>{u.role === "admin" ? "Not permitted" : u.extracts}</dd></div>
              </dl>
              <div className="mt-4">
                <div className="label">Row-level policies</div>
                {u.row_policies.length
                  ? <ul className="space-y-2">{u.row_policies.map((p) => <PolicyItem key={p.dataset + p.column} p={p} />)}</ul>
                  : <p className="text-sm text-muted">None: sees every row in their domains.</p>}
              </div>
              {u.role !== "admin" && <AccessCheck user={u} />}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
