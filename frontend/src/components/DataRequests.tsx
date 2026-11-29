import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api/client";
import type { DataRequest, DataRequestKind, DataRequestStatus, DatasetSummary } from "../api/types";
import { cx } from "../lib/cx";
import { Badge, Button, Icon, Modal, Spinner } from "./ui";

export const DR_STATUS: Record<DataRequestStatus, { label: string; tone: "neutral" | "blue" | "ok" | "bad" | "orange" }> = {
  open: { label: "Open", tone: "orange" },
  in_progress: { label: "In progress", tone: "blue" },
  done: { label: "Available", tone: "ok" },
  declined: { label: "Declined", tone: "bad" },
};

export const shortDate = (iso: string) =>
  new Date(iso).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });

/** "Can't find the data?" — ask the data team to add a dataset. */
export function NewDataRequestModal({ domains, defaultDomain, initialKind = "dataset", initialDataset, onClose, onCreated }: {
  domains: { code: string; name: string }[];
  defaultDomain?: string;
  initialKind?: DataRequestKind;
  initialDataset?: string;                    // column requests: preselected dataset
  onClose: () => void;
  onCreated?: (r: DataRequest) => void;
}) {
  const [kind, setKind] = useState<DataRequestKind>(initialKind);
  const [dataset, setDataset] = useState(initialDataset ?? "");
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  useEffect(() => {
    api.datasets().then((list) => { setDatasets(list); setDataset((d) => d || list[0]?.code || ""); }).catch(() => {});
  }, []);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [domain, setDomain] = useState(defaultDomain ?? domains[0]?.code ?? "");
  const [columns, setColumns] = useState("");
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<DataRequest | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api.createDataRequest({ kind, dataset: kind === "column" ? dataset : null, title, description, domain: domain || null,
        example_columns: columns || null, justification: why || null });
      setDone(r);
      onCreated?.(r);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={done ? "Request sent" : "Request new data"} onClose={onClose}>
      {done ? (
        <div className="space-y-4 text-sm">
          <p className="flex items-start gap-2 rounded-xl border border-ok/30 bg-ok/10 px-3.5 py-3 text-ok">
            <Icon name="check" className="mt-0.5" /> The data team has your request #{done.dataset_request_id}. You'll get an email when its status changes.
          </p>
          <p className="text-muted">You can follow it under <span className="text-fg">My requests → New data requests</span>.</p>
          <div className="flex justify-end"><Button variant="primary" onClick={onClose}>Close</Button></div>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <div className="-mt-1 grid grid-cols-2 gap-2" role="radiogroup" aria-label="What's missing">
            {([["dataset", "A new dataset", "A table that isn't in the catalog"], ["column", "A column", "Add a field to an existing dataset"]] as const).map(([k, label, hint]) => (
              <button key={k} type="button" role="radio" aria-checked={kind === k} onClick={() => setKind(k)}
                className={cx("rounded-xl border px-3 py-2.5 text-left transition", kind === k ? "border-blue bg-blue/10" : "border-line hover:border-line-strong hover:bg-raised")}>
                <div className="text-sm font-medium">{label}</div>
                <div className="text-xs text-muted">{hint}</div>
              </button>
            ))}
          </div>
          {kind === "column" ? (
            <div>
              <label className="label" htmlFor="dr-ds">Add it to</label>
              <select id="dr-ds" className="field" value={dataset} onChange={(e) => setDataset(e.target.value)} required>
                {datasets.map((d) => <option key={d.code} value={d.code}>{d.name} ({d.domain_name})</option>)}
              </select>
            </div>
          ) : domains.length > 1 && (
            <div>
              <label className="label" htmlFor="dr-domain">Area</label>
              <select id="dr-domain" className="field" value={domain} onChange={(e) => setDomain(e.target.value)}>
                {domains.map((d) => <option key={d.code} value={d.code}>{d.name}</option>)}
              </select>
            </div>
          )}
          <div>
            <label className="label" htmlFor="dr-title">{kind === "column" ? "Which column?" : "What data?"}</label>
            <input id="dr-title" className="field" required minLength={4} maxLength={160} value={title}
              onChange={(e) => setTitle(e.target.value)} placeholder={kind === "column" ? "e.g. Vendor GSTIN on payments" : "e.g. Purchase order lines"} autoFocus />
          </div>
          <div>
            <label className="label" htmlFor="dr-desc">Description</label>
            <textarea id="dr-desc" className="field min-h-24" required minLength={10} maxLength={3000} value={description}
              onChange={(e) => setDescription(e.target.value)} placeholder={kind === "column" ? "What the field means and where it comes from today (source system, report)." : "What the data is, where it lives today (system, report), how often it changes."} />
          </div>
          {kind === "dataset" && <div>
            <label className="label" htmlFor="dr-cols">Columns you'd expect <span className="normal-case text-faint">(optional)</span></label>
            <input id="dr-cols" className="field" maxLength={1000} value={columns} onChange={(e) => setColumns(e.target.value)}
              placeholder="PO number, vendor, line amount, GRN date" />
          </div>}
          <div>
            <label className="label" htmlFor="dr-why">Why you need it <span className="normal-case text-faint">(optional)</span></label>
            <input id="dr-why" className="field" maxLength={2000} value={why} onChange={(e) => setWhy(e.target.value)}
              placeholder="Three-way match for month-end close" />
          </div>
          {error && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">{error}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button variant="accent" disabled={busy}>{busy ? <Spinner /> : <Icon name="send" />} Send request</Button>
          </div>
        </form>
      )}
    </Modal>
  );
}

/** The requester's view of their new-data requests. */
export function MyDataRequests({ items }: { items: DataRequest[] }) {
  if (!items.length) return null;
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-semibold tracking-wide text-fg/90">New data requests</h2>
      {items.map((r) => (
        <article key={r.dataset_request_id} className="card p-4 sm:p-5">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <span className="font-mono text-sm text-blue-light">#{r.dataset_request_id}</span>
            <span className="min-w-0 flex-1 truncate font-medium">{r.title}</span>
            <KindBadge r={r} />
            <span className="text-xs text-faint">{shortDate(r.created_at)}</span>
            <Badge tone={DR_STATUS[r.status].tone} className="px-2 py-1 text-xs">{DR_STATUS[r.status].label}</Badge>
          </div>
          <p className="mt-2 line-clamp-2 text-sm text-muted">{r.description}</p>
          {r.admin_note && (
            <p className="mt-3 rounded-lg border border-line bg-raised px-3 py-2 text-sm">
              <span className="text-faint">{r.handled_by_name ?? "Data team"}:</span> {r.admin_note}
            </p>
          )}
        </article>
      ))}
    </section>
  );
}

export function KindBadge({ r }: { r: DataRequest }) {
  return r.kind === "column"
    ? <Badge tone="blue">Column · {r.dataset_name}</Badge>
    : <Badge>New dataset</Badge>;
}
