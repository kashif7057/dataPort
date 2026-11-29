import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { Column, ColumnPatch, DatasetDetail, DatasetPatch, DatasetSummary, HistoryEntry } from "../../api/types";
import { cx } from "../../lib/cx";
import { fmtCount, relativeTime } from "../../lib/format";
import { SENSITIVITY_TONE } from "../DatasetList";
import { Badge, Button, Icon, Modal, Spinner } from "../ui";

const FLAGS = [
  ["is_dimension", "Dimension", "Categorical; filter by value, value list indexed"],
  ["is_measure", "Measure", "Numeric amount; range filters"],
  ["is_date", "Date", "Can drive the time range"],
  ["is_pii", "PII", "Masked unless the user has a PII grant"],
  ["is_identifier", "Identifier", "High-cardinality key; never indexed"],
] as const;
type Flag = (typeof FLAGS)[number][0];

function flagTone(f: Flag) {
  return f === "is_pii" ? "orange" : f === "is_identifier" ? "neutral" : "blue";
}

/** One column, editable inline. */
function ColumnRow({ ds, col, onSaved }: { ds: string; col: Column; onSaved: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(() => ({
    display_name: col.display_name, business_description: col.description, synonyms: col.synonyms.join(", "),
    unit: col.unit ?? "", format_regex: col.format_regex ?? "",
    ...Object.fromEntries(FLAGS.map(([f]) => [f, col[f]])) as Record<Flag, boolean>,
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    const body: ColumnPatch = {};
    if (draft.display_name !== col.display_name) body.display_name = draft.display_name;
    if (draft.business_description !== col.description) body.business_description = draft.business_description;
    const syn = draft.synonyms.split(",").map((s) => s.trim()).filter(Boolean);
    if ([...syn].sort().join("|") !== [...col.synonyms].sort().join("|")) body.synonyms = syn;
    if (draft.unit !== (col.unit ?? "")) body.unit = draft.unit;
    if (draft.format_regex !== (col.format_regex ?? "")) body.format_regex = draft.format_regex;
    for (const [f] of FLAGS) if (draft[f] !== col[f]) body[f] = draft[f];
    if (!Object.keys(body).length) { setOpen(false); return; }
    setBusy(true);
    setError(null);
    try {
      const r = await api.patchColumn(ds, col.name, body);
      setOpen(false);
      onSaved(`Saved ${col.name}: ${r.changed.join(", ")}${r.stats_refresh_queued ? ". Stats refresh queued." : ""}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const flags = FLAGS.filter(([f]) => col[f]);
  return (
    <div className={cx("border-b border-line last:border-0", open && "bg-raised/40")}>
      <button onClick={() => setOpen(!open)} aria-expanded={open}
        className="grid w-full grid-cols-[1fr_auto] items-start gap-3 px-4 py-3 text-left transition hover:bg-raised/50 md:grid-cols-[14rem_1fr_auto]">
        <div className="min-w-0">
          <div className="truncate font-medium">{col.display_name}</div>
          <div className="truncate font-mono text-[11px] text-faint">{col.name} · {col.data_type}</div>
        </div>
        <div className="col-span-2 order-last min-w-0 md:order-none md:col-span-1">
          <p className="line-clamp-2 text-sm text-muted">{col.description}</p>
          {col.synonyms.length > 0 && <p className="mt-1 truncate text-[11px] text-faint">aka {col.synonyms.join(", ")}</p>}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1">
          {flags.map(([f, label]) => <Badge key={f} tone={flagTone(f)}>{label}</Badge>)}
          <Icon name="edit" className="ml-1 size-3.5 text-faint" />
        </div>
      </button>
      {open && (
        <div className="grid gap-4 px-4 pb-4 md:grid-cols-2">
          <div>
            <label className="label">Display name</label>
            <input className="field" value={draft.display_name} onChange={(e) => setDraft({ ...draft, display_name: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="label">Unit</label>
              <input className="field" value={draft.unit} placeholder="INR, %, days" onChange={(e) => setDraft({ ...draft, unit: e.target.value })} />
            </div>
            <div>
              <label className="label">Format (regex)</label>
              <input className="field font-mono text-xs" value={draft.format_regex} placeholder="^INV-\d+$"
                onChange={(e) => setDraft({ ...draft, format_regex: e.target.value })} />
            </div>
          </div>
          <div className="md:col-span-2">
            <label className="label">Business description <span className="normal-case text-faint">(shown to users and the assistant)</span></label>
            <textarea className="field min-h-20" value={draft.business_description}
              onChange={(e) => setDraft({ ...draft, business_description: e.target.value })} />
          </div>
          <div className="md:col-span-2">
            <label className="label">Synonyms <span className="normal-case text-faint">(comma separated; words people use for this column)</span></label>
            <input className="field" value={draft.synonyms} onChange={(e) => setDraft({ ...draft, synonyms: e.target.value })} />
          </div>
          <div className="md:col-span-2">
            <div className="label">Flags</div>
            <div className="flex flex-wrap gap-2">
              {FLAGS.map(([f, label, hint]) => (
                <label key={f} title={hint}
                  className={cx("flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 text-sm transition",
                    draft[f] ? (f === "is_pii" ? "border-orange/50 bg-orange/10" : "border-blue/50 bg-blue/10") : "border-line hover:border-line-strong")}>
                  <input type="checkbox" className="accent-blue" checked={draft[f]} onChange={(e) => setDraft({ ...draft, ...({ [f]: e.target.checked } as Partial<Record<Flag, boolean>>) })} />
                  {label}
                </label>
              ))}
            </div>
            {draft.is_pii && !col.is_pii && (
              <p className="mt-2 text-xs text-orange-ink">Marking as PII deletes its indexed values and samples immediately; existing grants decide who sees it unmasked.</p>
            )}
          </div>
          {error && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad md:col-span-2">{error}</p>}
          <div className="flex justify-end gap-2 md:col-span-2">
            <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" onClick={save} disabled={busy}>{busy ? <Spinner /> : <Icon name="check" />} Save column</Button>
          </div>
        </div>
      )}
    </div>
  );
}

function DatasetForm({ ds, onSaved }: { ds: DatasetDetail; onSaved: (msg: string) => void }) {
  const [draft, setDraft] = useState<Required<DatasetPatch>>({
    name: ds.name, description: ds.description, owner: ds.owner, refresh_frequency: ds.refresh_frequency, sensitivity_level: ds.sensitivity_level,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dirty = (Object.keys(draft) as (keyof DatasetPatch)[]).filter((k) => draft[k] !== ds[k]);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.patchDataset(ds.code, Object.fromEntries(dirty.map((k) => [k, draft[k]])) as DatasetPatch);
      onSaved(`Saved ${ds.name}: ${dirty.join(", ")}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <div className="sm:col-span-2">
        <label className="label">Name</label>
        <input className="field" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
      </div>
      <div className="sm:col-span-2">
        <label className="label">Description</label>
        <textarea className="field min-h-20" value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
      </div>
      <div>
        <label className="label">Owner</label>
        <input className="field" value={draft.owner} onChange={(e) => setDraft({ ...draft, owner: e.target.value })} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="label">Refresh</label>
          <input className="field" value={draft.refresh_frequency} onChange={(e) => setDraft({ ...draft, refresh_frequency: e.target.value })} />
        </div>
        <div>
          <label className="label">Sensitivity</label>
          <select className="field" value={draft.sensitivity_level}
            onChange={(e) => setDraft({ ...draft, sensitivity_level: e.target.value as DatasetDetail["sensitivity_level"] })}>
            {["internal", "confidential", "restricted"].map((s) => <option key={s}>{s}</option>)}
          </select>
        </div>
      </div>
      {error && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad sm:col-span-2">{error}</p>}
      <div className="flex justify-end sm:col-span-2">
        <Button variant="primary" onClick={save} disabled={busy || !dirty.length}>{busy ? <Spinner /> : <Icon name="check" />} Save dataset</Button>
      </div>
    </div>
  );
}

/** UI edits store {before: {...}, after: {...}}; catalog.yaml loads store whole rows (arrays, before = null). */
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const isFieldChange = (h: HistoryEntry) => isObj(h.change) && isObj(h.change.before) && isObj(h.change.after);

function HistoryModal({ onClose }: { onClose: () => void }) {
  const [items, setItems] = useState<HistoryEntry[] | null>(null);
  useEffect(() => { api.catalogHistory().then(setItems).catch(() => setItems([])); }, []);
  const show = (v: unknown) => (Array.isArray(v) ? v.join(", ") : v === null || v === "" ? "—" : String(v));
  return (
    <Modal title="Metadata change history" onClose={onClose} wide>
      {items === null ? <div className="grid place-items-center py-10"><Spinner /></div>
        : items.length === 0 ? <p className="py-6 text-center text-muted">No edits yet.</p> : (
          <ol className="space-y-3">
            {items.map((h) => (
              <li key={h.history_id} className="rounded-xl border border-line p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={h.object_type === "dataset" ? "blue" : "neutral"}>{h.object_type}</Badge>
                  <span className="font-mono text-xs text-blue-light">{h.object_key}</span>
                  <span className="ml-auto text-xs text-faint">{h.changed_by} · {relativeTime(h.changed_at)}</span>
                </div>
                {!isFieldChange(h) ? (
                  <p className="mt-2 text-xs text-muted">{h.changed_by === "catalog.yaml" ? "Loaded from catalog.yaml" : "Changed"}{h.change?.before == null ? " (created)" : ""}</p>
                ) : <dl className="mt-2 space-y-1">
                  {Object.keys(h.change.after).map((k) => (
                    <div key={k} className="grid grid-cols-[150px_1fr] gap-2 text-xs">
                      <dt className="truncate text-faint">{k}</dt>
                      <dd><span className="text-bad/80 line-through">{show(h.change.before[k])}</span> <span className="text-ok">{show(h.change.after[k])}</span></dd>
                    </div>
                  ))}
                </dl>}
              </li>
            ))}
          </ol>
        )}
    </Modal>
  );
}

/** Admin: browse every dataset, edit dataset and column metadata, re-profile, export catalog.yaml. */
export function CatalogEditor() {
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [code, setCode] = useState<string | null>(null);
  const [detail, setDetail] = useState<DatasetDetail | null>(null);
  const [q, setQ] = useState("");
  const [toast, setToast] = useState<string | null>(null);
  const [history, setHistory] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    api.datasets().then((list) => { setDatasets(list); setCode((c) => c ?? list[0]?.code ?? null); }).catch((e) => setError(e.message));
  }, [version]);
  useEffect(() => {
    if (!code) return;
    setDetail(null);
    api.dataset(code).then(setDetail).catch((e) => setError(e.message));
  }, [code, version]);

  const saved = useCallback((msg: string) => {
    setToast(msg);
    setVersion((v) => v + 1);
    setTimeout(() => setToast(null), 4000);
  }, []);

  const cols = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (detail?.columns ?? []).filter((c) => !needle || [c.name, c.display_name, c.description, ...c.synonyms].join(" ").toLowerCase().includes(needle));
  }, [detail, q]);

  async function run(fn: () => Promise<unknown>, msg: string) {
    try { await fn(); setToast(msg); setTimeout(() => setToast(null), 4000); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }

  const byDomain = datasets.reduce<Record<string, DatasetSummary[]>>((m, d) => ((m[d.domain_name] ??= []).push(d), m), {});

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Catalog</h1>
          <p className="mt-1 text-sm text-muted sm:text-base">The metadata users and the assistant rely on. Edits apply immediately and are recorded.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="ghost" onClick={() => setHistory(true)}><Icon name="history" />History</Button>
          <Button variant="ghost" onClick={() => run(api.refreshStats, "Stats refresh queued; the worker re-profiles the warehouse.")}><Icon name="refresh" />Refresh stats</Button>
          <Button onClick={() => run(api.exportCatalog, "catalog.yaml downloaded. Commit it to keep UI edits in Git.")}><Icon name="download" />Export catalog.yaml</Button>
        </div>
      </div>
      {toast && <div className="rise flex items-center gap-2 rounded-xl border border-ok/30 bg-ok/10 px-4 py-2.5 text-sm text-ok"><Icon name="check" />{toast}</div>}
      {error && <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">{error} <button className="ml-2 underline" onClick={() => setError(null)}>Dismiss</button></p>}
      {history && <HistoryModal onClose={() => setHistory(false)} />}

      <div className="grid gap-5 lg:grid-cols-[260px_1fr]">
        <nav className="flex gap-2 overflow-x-auto pb-1 lg:block lg:space-y-4 lg:overflow-visible">
          {Object.entries(byDomain).map(([dn, list]) => (
            <div key={dn} className="flex shrink-0 gap-2 lg:block lg:space-y-1">
              <div className="label hidden lg:block">{dn}</div>
              {list.map((d) => (
                <button key={d.code} onClick={() => setCode(d.code)}
                  className={cx("block shrink-0 rounded-xl border px-3 py-2 text-left transition lg:w-full",
                    code === d.code ? "border-blue/60 bg-blue/10" : "border-line hover:border-line-strong hover:bg-raised")}>
                  <div className="whitespace-nowrap text-sm font-medium lg:whitespace-normal">{d.name}</div>
                  <div className="text-[11px] text-faint">{d.column_count} columns · {fmtCount(d.row_count)} rows</div>
                </button>
              ))}
            </div>
          ))}
        </nav>

        {!detail ? <div className="grid place-items-center py-20"><Spinner /></div> : (
          <div className="min-w-0 space-y-5">
            <section className="card p-5">
              <div className="mb-4 flex flex-wrap items-center gap-2">
                <Badge tone={SENSITIVITY_TONE[detail.sensitivity_level]}>{detail.sensitivity_level}</Badge>
                <Badge>{detail.domain_name}</Badge>
                <span className="font-mono text-xs text-faint">{detail.code}</span>
                <span className="ml-auto text-xs text-faint">stats {relativeTime(detail.stats_refreshed_at)}</span>
              </div>
              <DatasetForm key={detail.code + version} ds={detail} onSaved={saved} />
            </section>

            <section className="card overflow-hidden">
              <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
                <h3 className="text-sm font-semibold">Columns <span className="text-faint">({detail.columns.length})</span></h3>
                <div className="relative ml-auto w-full sm:w-64">
                  <Icon name="search" className="absolute left-2.5 top-2.5 size-3.5 text-faint" />
                  <input className="field py-1.5 pl-8" placeholder="Search columns, synonyms…" value={q} onChange={(e) => setQ(e.target.value)} />
                </div>
              </div>
              {cols.map((c) => <ColumnRow key={c.name + version} ds={detail.code} col={c} onSaved={saved} />)}
              {cols.length === 0 && <p className="px-4 py-8 text-center text-sm text-muted">No column matches “{q}”.</p>}
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
