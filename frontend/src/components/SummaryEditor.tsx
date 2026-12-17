import type { ReactNode } from "react";
import type { AggFn, DatasetDetail, Grain, GroupKey, Measure, MeasureFilter, QuerySpec, WindowCalc, WindowFn } from "../api/types";
import { availableColumns, measureRef, resolve } from "../lib/spec";
import { Icon, SectionTitle } from "./ui";

const NUMERIC = new Set(["smallint", "integer", "bigint", "numeric", "real", "double precision"]);
const FN_LABEL: Record<AggFn, string> = {
  sum: "Total of", avg: "Average of", count: "Count of rows", count_distinct: "Number of different",
  min: "Lowest", max: "Highest",
};
const GRAINS: [Grain | "", string][] = [["", "exact date"], ["day", "by day"], ["week", "by week"], ["month", "by month"],
  ["quarter", "by quarter"], ["year", "by calendar year"], ["fy", "by financial year"]];
const WIN: [WindowFn, string][] = [
  ["rank", "Rank"], ["dense_rank", "Rank (no gaps)"], ["row_number", "Position"], ["share_of_total", "% share of total"],
  ["running_total", "Running total"], ["change_vs_previous", "Change vs previous period"],
  ["pct_change_vs_previous", "% change vs previous period"], ["moving_avg_3", "3-period moving average"],
];
const RANK = new Set<WindowFn>(["rank", "dense_rank", "row_number"]);
const TIME = new Set<WindowFn>(["running_total", "change_vs_previous", "pct_change_vs_previous", "moving_avg_3"]);
const OPS: [MeasureFilter["op"], string][] = [["gte", "at least"], ["lte", "at most"], ["gt", "more than"], ["lt", "less than"], ["eq", "equal to"]];

function Row({ children, onRemove }: { children: ReactNode; onRemove: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-raised/40 p-2">
      {children}
      <button onClick={onRemove} className="ml-auto rounded-md p-1 text-faint hover:bg-raised hover:text-bad" aria-label="Remove"><Icon name="x" /></button>
    </div>
  );
}

const AddButton = ({ onClick, children }: { onClick: () => void; children: ReactNode }) => (
  <button onClick={onClick} className="inline-flex items-center gap-1.5 text-xs text-blue-light hover:underline"><Icon name="plus" className="size-3.5" />{children}</button>
);

/** Totals grouped by keys, filters on totals, and rankings / trends over them. Builds the spec, never SQL. */
export function SummaryEditor({ spec, details, onChange, issues }: {
  spec: QuerySpec;
  details: Record<string, DatasetDetail>;
  onChange: (patch: Partial<QuerySpec>) => void;
  issues: string[];
}) {
  const cols = availableColumns(spec, details).filter((c) => !c.column.is_pii);
  const groupable = cols.filter((c) => c.column.is_dimension || c.column.is_date || !NUMERIC.has(c.column.data_type));
  const numeric = cols.filter((c) => NUMERIC.has(c.column.data_type) && !c.column.is_identifier);
  const label = (ref: string) => resolve(ref, spec, details)?.column.display_name ?? ref;

  const keys = spec.group_by ?? [];
  const measures = spec.measures ?? [];
  const windows = spec.windows ?? [];
  const mfilters = spec.measure_filters ?? [];
  const refs = measures.map(measureRef);
  const mLabel = (ref: string) => {
    const m = measures.find((x) => measureRef(x) === ref);
    return !m ? ref : m.fn === "count" ? "Rows" : `${FN_LABEL[m.fn]} ${label(m.column ?? "")}`;
  };
  const hasTime = keys.some((k) => resolve(k.column, spec, details)?.column.is_date);

  const setKeys = (g: GroupKey[]) => onChange({ group_by: g, windows: windows.map((w) => ({ ...w, partition_by: (w.partition_by ?? []).filter((p) => g.some((k) => k.column === p)) })) });
  const setMeasures = (m: Measure[]) => {
    const live = new Set(m.map(measureRef));
    onChange({ measures: m, windows: windows.filter((w) => live.has(w.measure)), measure_filters: mfilters.filter((f) => live.has(f.measure)) });
  };
  const columnsFor = (fn: AggFn) => (fn === "sum" || fn === "avg" ? numeric : fn === "min" || fn === "max" ? [...numeric, ...cols.filter((c) => c.column.is_date)] : cols);

  return (
    <section className="card space-y-5 p-5">
      <SectionTitle><span className="flex items-center gap-2"><Icon name="chart" className="text-blue-light" /> Summary</span></SectionTitle>

      <div>
        <div className="label">Group by</div>
        <div className="space-y-2">
          {keys.map((k, i) => {
            const isDate = resolve(k.column, spec, details)?.column.is_date;
            return (
              <Row key={i} onRemove={() => setKeys(keys.filter((_, j) => j !== i))}>
                <span className="text-sm font-medium">{label(k.column)}</span>
                {isDate && (
                  <select className="field w-auto py-1 text-xs" value={k.grain ?? ""} aria-label="Date bucket"
                    onChange={(e) => setKeys(keys.map((x, j) => (j === i ? { ...x, grain: (e.target.value || null) as Grain | null } : x)))}>
                    {GRAINS.map(([g, t]) => <option key={g} value={g}>{t}</option>)}
                  </select>
                )}
              </Row>
            );
          })}
          <select className="field w-auto py-1.5 text-sm" value="" aria-label="Add a group-by column"
            onChange={(e) => {
              const c = groupable.find((x) => x.ref === e.target.value);
              if (c) setKeys([...keys, { column: c.ref, grain: c.column.is_date ? "month" : null }]);
            }}>
            <option value="">{keys.length ? "+ Group by another column…" : "+ Group by… (none = one line of grand totals)"}</option>
            {groupable.filter((c) => !keys.some((k) => k.column === c.ref)).map((c) => (
              <option key={c.ref} value={c.ref}>{c.column.display_name}{c.dataset.code !== spec.dataset ? ` (${c.dataset.name})` : ""}</option>
            ))}
          </select>
        </div>
      </div>

      <div>
        <div className="label">Totals</div>
        <div className="space-y-2">
          {measures.map((m, i) => (
            <Row key={i} onRemove={() => setMeasures(measures.filter((_, j) => j !== i))}>
              <select className="field w-auto py-1 text-sm" value={m.fn} aria-label="Calculation"
                onChange={(e) => {
                  const fn = e.target.value as AggFn;
                  const ok = fn === "count" ? null : columnsFor(fn).some((c) => c.ref === m.column) ? m.column : columnsFor(fn)[0]?.ref ?? null;
                  setMeasures(measures.map((x, j) => (j === i ? { ...x, fn, column: ok } : x)));
                }}>
                {(Object.keys(FN_LABEL) as AggFn[]).map((f) => <option key={f} value={f}>{FN_LABEL[f]}</option>)}
              </select>
              {m.fn !== "count" && (
                <select className="field w-auto py-1 text-sm" value={m.column ?? ""} aria-label="Column"
                  onChange={(e) => setMeasures(measures.map((x, j) => (j === i ? { ...x, column: e.target.value } : x)))}>
                  {columnsFor(m.fn).map((c) => <option key={c.ref} value={c.ref}>{c.column.display_name}</option>)}
                </select>
              )}
            </Row>
          ))}
          <AddButton onClick={() => setMeasures([...measures, numeric[0] ? { fn: "sum", column: numeric[0].ref } : { fn: "count" }])}>Add a total</AddButton>
        </div>
      </div>

      <div>
        <div className="label">Rankings &amp; trends</div>
        <div className="space-y-2">
          {windows.map((w, i) => {
            const set = (patch: Partial<WindowCalc>) => onChange({ windows: windows.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
            return (
              <Row key={i} onRemove={() => onChange({ windows: windows.filter((_, j) => j !== i) })}>
                <select className="field w-auto py-1 text-sm" value={w.fn} aria-label="Calculation"
                  onChange={(e) => { const fn = e.target.value as WindowFn; set({ fn, top: RANK.has(fn) ? w.top : null }); }}>
                  {WIN.map(([f, t]) => <option key={f} value={f} disabled={TIME.has(f) && !hasTime}>{t}{TIME.has(f) && !hasTime ? " (group by a date first)" : ""}</option>)}
                </select>
                <span className="text-xs text-muted">of</span>
                <select className="field w-auto py-1 text-sm" value={w.measure} aria-label="Total" onChange={(e) => set({ measure: e.target.value })}>
                  {refs.map((r) => <option key={r} value={r}>{mLabel(r)}</option>)}
                </select>
                {keys.filter((k) => !resolve(k.column, spec, details)?.column.is_date || !TIME.has(w.fn)).length > 0 && (
                  <>
                    <span className="text-xs text-muted">within</span>
                    {keys.map((k) => {
                      const on = (w.partition_by ?? []).includes(k.column);
                      return (
                        <button key={k.column} onClick={() => set({ partition_by: on ? (w.partition_by ?? []).filter((p) => p !== k.column) : [...(w.partition_by ?? []), k.column] })}
                          className={on ? "rounded-full border border-blue bg-blue/15 px-2.5 py-0.5 text-xs text-blue-light" : "rounded-full border border-line px-2.5 py-0.5 text-xs text-muted hover:text-fg"}>
                          each {label(k.column)}
                        </button>
                      );
                    })}
                  </>
                )}
                {RANK.has(w.fn) && (
                  <label className="flex items-center gap-1.5 text-xs text-muted">
                    keep top
                    <input type="number" min={1} max={1000} className="field w-20 py-1 text-sm" value={w.top ?? ""} placeholder="all"
                      onChange={(e) => set({ top: e.target.value ? Math.max(1, Math.min(1000, Number(e.target.value))) : null })} />
                  </label>
                )}
              </Row>
            );
          })}
          {refs.length > 0 && <AddButton onClick={() => onChange({ windows: [...windows, { fn: "rank", measure: refs[0], partition_by: [], order: "desc" }] })}>Add a ranking or trend</AddButton>}
        </div>
      </div>

      <div>
        <div className="label">Only show groups where</div>
        <div className="space-y-2">
          {mfilters.map((f, i) => {
            const set = (patch: Partial<MeasureFilter>) => onChange({ measure_filters: mfilters.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
            return (
              <Row key={i} onRemove={() => onChange({ measure_filters: mfilters.filter((_, j) => j !== i) })}>
                <select className="field w-auto py-1 text-sm" value={f.measure} aria-label="Total" onChange={(e) => set({ measure: e.target.value })}>
                  {refs.map((r) => <option key={r} value={r}>{mLabel(r)}</option>)}
                </select>
                <select className="field w-auto py-1 text-sm" value={f.op} aria-label="Comparison" onChange={(e) => set({ op: e.target.value as MeasureFilter["op"] })}>
                  {OPS.map(([o, t]) => <option key={o} value={o}>{t}</option>)}
                </select>
                <input className="field w-36 py-1 text-sm" value={f.values[0] ?? ""} placeholder="e.g. 10 lakh"
                  onChange={(e) => set({ values: [e.target.value] })} aria-label="Value" />
              </Row>
            );
          })}
          {refs.length > 0 && <AddButton onClick={() => onChange({ measure_filters: [...mfilters, { measure: refs[0], op: "gte", values: [""] }] })}>Add a condition on a total</AddButton>}
        </div>
      </div>

      <p className="text-xs text-faint">DataPort answers <em>what</em> the data says: totals, rankings and trends for the period and filters you choose. It doesn't explain <em>why</em>.</p>
      {issues.map((m) => <p key={m} className="text-xs text-bad">{m}</p>)}
    </section>
  );
}
