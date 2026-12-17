import type { DatasetDetail, QuerySpec, TimePreset, TimeRange } from "../api/types";
import { cx } from "../lib/cx";
import { availableColumns } from "../lib/spec";
import { Icon, SectionTitle } from "./ui";

const PRESETS: { id: TimePreset; label: string }[] = [
  { id: "last_7d", label: "Last 7 days" },
  { id: "last_30d", label: "Last 30 days" },
  { id: "current_month", label: "This month" },
  { id: "prev_month", label: "Last month" },
  { id: "current_quarter", label: "This quarter" },
  { id: "prev_quarter", label: "Last quarter" },
  { id: "current_fy", label: "This FY" },
  { id: "prev_fy", label: "Last FY" },
  { id: "custom", label: "Custom" },
];

export function TimeAndSort({ spec, details, onTime, onSort, onRowCap, timeIssues, sortOptions }: {
  sortOptions?: { ref: string; label: string }[];      // summaries: group keys, totals and rankings
  spec: QuerySpec;
  details: Record<string, DatasetDetail>;
  onTime: (t: TimeRange | null) => void;
  onSort: (s: QuerySpec["sort"]) => void;
  onRowCap: (n: number) => void;
  timeIssues: string[];
}) {
  const cols = availableColumns(spec, details);
  const dateCols = cols.filter((c) => c.column.is_date);
  const sortable = cols.filter((c) => !c.column.is_pii);
  const base = details[spec.dataset];
  const tr = spec.time_range;
  const sort = spec.sort[0];

  return (
    <section className="card grid gap-6 p-5 lg:grid-cols-[1.6fr_1fr]">
      <div>
        <SectionTitle right={
          <label className="flex items-center gap-2 text-xs text-muted">
            <input type="checkbox" className="accent-blue" checked={!!tr}
              onChange={(e) => onTime(e.target.checked ? { preset: "current_fy", column: null } : null)} />
            Limit by date
          </label>}>
          <span className="flex items-center gap-2"><Icon name="calendar" className="text-blue-light" /> Time period</span>
        </SectionTitle>
        {!tr && <p className="text-sm text-muted">All dates included.</p>}
        {tr && (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-1.5">
              {PRESETS.map((p) => (
                <button key={p.id} onClick={() => onTime({ ...tr, preset: p.id })}
                  className={cx("rounded-full border px-3 py-1 text-xs transition",
                    tr.preset === p.id ? "border-blue bg-blue text-on-primary" : "border-line text-muted hover:border-line-strong hover:text-fg")}>
                  {p.label}
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <label className="label">Date column</label>
                <select className="field w-auto" value={tr.column ?? ""} onChange={(e) => onTime({ ...tr, column: e.target.value || null })}>
                  <option value="">{base?.default_date_column ? `Default (${base.columns.find((c) => c.name === base.default_date_column)?.display_name})` : "Choose…"}</option>
                  {dateCols.map((c) => <option key={c.ref} value={c.ref}>{c.column.display_name}{c.dataset.code !== spec.dataset ? ` (${c.dataset.name})` : ""}</option>)}
                </select>
              </div>
              {tr.preset === "custom" && (
                <>
                  <div><label className="label">From</label>
                    <input type="date" className="field w-auto" value={tr.start ?? ""} onChange={(e) => onTime({ ...tr, start: e.target.value || null })} /></div>
                  <div><label className="label">To</label>
                    <input type="date" className="field w-auto" value={tr.end ?? ""} onChange={(e) => onTime({ ...tr, end: e.target.value || null })} /></div>
                </>
              )}
            </div>
            <p className="text-xs text-faint">Indian fiscal year: 1 April – 31 March. Quarters: Apr–Jun, Jul–Sep, Oct–Dec, Jan–Mar.</p>
          </div>
        )}
        {timeIssues.map((m) => <p key={m} className="mt-2 text-xs text-bad">{m}</p>)}
      </div>

      <div className="space-y-4">
        <div>
          <SectionTitle><span className="flex items-center gap-2"><Icon name="sort" className="text-blue-light" /> Sort &amp; size</span></SectionTitle>
          <div className="flex gap-2">
            <select className="field" value={sort?.column ?? ""}
              onChange={(e) => onSort(e.target.value ? [{ column: e.target.value, direction: sort?.direction ?? "desc" }] : [])}>
              <option value="">Default order</option>
              {(sortOptions ?? sortable.map((c) => ({ ref: c.ref, label: c.column.display_name }))).map((o) => <option key={o.ref} value={o.ref}>{o.label}</option>)}
            </select>
            <select className="field w-auto" disabled={!sort} value={sort?.direction ?? "desc"}
              onChange={(e) => sort && onSort([{ ...sort, direction: e.target.value as "asc" | "desc" }])}>
              <option value="desc">High → low</option>
              <option value="asc">Low → high</option>
            </select>
          </div>
        </div>
        <div>
          <label className="label">{sortOptions ? "Maximum lines" : "Maximum rows"}</label>
          <select className="field" value={spec.row_cap} onChange={(e) => onRowCap(Number(e.target.value))}>
            {[...new Set([5, 10, 25, 100, 1_000, 10_000, 50_000, 100_000, 500_000, spec.row_cap])].sort((a, b) => a - b)
              .map((n) => <option key={n} value={n}>{n.toLocaleString("en-IN")}</option>)}
          </select>
        </div>
      </div>
    </section>
  );
}
