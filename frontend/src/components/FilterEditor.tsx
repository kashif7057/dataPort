import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { DatasetDetail, FilterOp, QuerySpec, SpecFilter, ValueOption, VerifyResult } from "../api/types";
import { useDebounced } from "../hooks/useDebounced";
import { cx } from "../lib/cx";
import { fmtNumber } from "../lib/format";
import { arity, availableColumns, newFilter, OP_LABELS, opsFor, resolve, type ResolvedColumn } from "../lib/spec";
import { Button, Icon, SectionTitle } from "./ui";

export function FilterEditor({ spec, details, onChange, issues }: {
  spec: QuerySpec;
  details: Record<string, DatasetDetail>;
  onChange: (filters: SpecFilter[]) => void;
  issues: Record<number, string[]>;
}) {
  // PII columns can only be filtered with a PII grant; the compiler enforces it, the UI just hides them.
  const columns = availableColumns(spec, details).filter((c) => !c.column.is_pii);

  const update = (i: number, f: SpecFilter) => onChange(spec.filters.map((x, j) => (j === i ? f : x)));
  const remove = (i: number) => onChange(spec.filters.filter((_, j) => j !== i));
  const add = () => {
    const first = columns.find((c) => c.column.has_value_list) ?? columns[0];
    if (first) onChange([...spec.filters, newFilter(first.ref, first.column)]);
  };

  return (
    <section className="card p-5">
      <SectionTitle right={<Button variant="ghost" className="px-2 py-1 text-xs" onClick={add}><Icon name="plus" className="size-3.5" />Add filter</Button>}>
        <span className="flex items-center gap-2"><Icon name="filter" className="text-blue-light" /> Filters</span>
      </SectionTitle>
      {spec.filters.length === 0 && (
        <p className="rounded-lg border border-dashed border-line px-4 py-5 text-center text-sm text-muted">
          No filters: every row in the time range is included.
        </p>
      )}
      <div className="space-y-2.5">
        {spec.filters.map((f, i) => (
          <FilterRow key={i} filter={f} columns={columns} resolved={resolve(f.column, spec, details)}
                     onChange={(nf) => update(i, nf)} onRemove={() => remove(i)} issues={issues[i] ?? []} />
        ))}
      </div>
    </section>
  );
}

function FilterRow({ filter, columns, resolved, onChange, onRemove, issues }: {
  filter: SpecFilter;
  columns: ResolvedColumn[];
  resolved: ResolvedColumn | null;
  onChange: (f: SpecFilter) => void;
  onRemove: () => void;
  issues: string[];
}) {
  const ops = resolved ? opsFor(resolved.column) : (["eq"] as FilterOp[]);
  const datasets = [...new Set(columns.map((c) => c.dataset.code))];

  return (
    <div className={cx("rounded-xl border bg-ink/40 p-3", issues.length ? "border-bad/50" : "border-line")}>
      <div className="flex flex-wrap items-start gap-2">
        <select className="field w-auto min-w-[180px] flex-1" value={filter.column}
          onChange={(e) => {
            const c = columns.find((x) => x.ref === e.target.value);
            if (c) onChange(newFilter(c.ref, c.column));
          }}>
          {datasets.map((code) => (
            <optgroup key={code} label={columns.find((c) => c.dataset.code === code)?.dataset.name}>
              {columns.filter((c) => c.dataset.code === code).map((c) => (
                <option key={c.ref} value={c.ref}>{c.column.display_name}</option>
              ))}
            </optgroup>
          ))}
        </select>
        <select className="field w-auto" value={filter.op}
          onChange={(e) => onChange({ ...filter, op: e.target.value as FilterOp, values: arity(e.target.value as FilterOp) === "many" ? filter.values : filter.values.slice(0, 2) })}>
          {ops.map((op) => <option key={op} value={op}>{OP_LABELS[op]}</option>)}
        </select>
        <button onClick={onRemove} className="ml-auto rounded-lg p-2 text-faint hover:bg-raised hover:text-white" title="Remove filter">
          <Icon name="x" />
        </button>
      </div>
      {resolved && arity(filter.op) !== 0 && (
        <div className="mt-2">
          {resolved.column.has_value_list
            ? <TokenInput filter={filter} col={resolved} onChange={onChange} />
            : <PlainValues filter={filter} col={resolved} onChange={onChange} />}
        </div>
      )}
      {issues.map((m) => <p key={m} className="mt-2 text-xs text-bad">{m}</p>)}
    </div>
  );
}

/** Values from the column's distinct-value list: autocomplete + "did you mean?" verification. */
function TokenInput({ filter, col, onChange }: { filter: SpecFilter; col: ResolvedColumn; onChange: (f: SpecFilter) => void }) {
  const multi = arity(filter.op) === "many";
  const [text, setText] = useState("");
  const [options, setOptions] = useState<ValueOption[]>([]);
  const [open, setOpen] = useState(false);
  const [checks, setChecks] = useState<Record<string, VerifyResult>>({});
  const q = useDebounced(text, 180);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    api.values(col.dataset.code, col.column.name, q, ctrl.signal).then(setOptions).catch(() => {});
    return () => ctrl.abort();
  }, [q, open, col.dataset.code, col.column.name]);

  useEffect(() => {
    const close = (e: MouseEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  async function addValue(raw: string) {
    const v = raw.trim();
    if (!v || filter.values.includes(v)) return;
    const values = multi ? [...filter.values, v] : [v];
    onChange({ ...filter, values });
    setText("");
    setOpen(multi);
    try {
      const { results } = await api.verify(col.dataset.code, col.column.name, [v]);
      const r = results[0];
      if (r.status === "corrected" && r.value) {
        // capitalisation fix: swap silently but remember it, so the chip can say so
        onChange({ ...filter, values: values.map((x) => (x === v ? r.value! : x)) });
        setChecks((c) => ({ ...c, [r.value!]: r }));
      } else {
        setChecks((c) => ({ ...c, [v]: r }));
      }
    } catch { /* verification is advisory; the compiler is the real check */ }
  }

  const replace = (from: string, to: string) => {
    onChange({ ...filter, values: [...new Set(filter.values.map((x) => (x === from ? to : x)))] });
    setChecks((c) => ({ ...c, [to]: { input: to, status: "exact", value: to, suggestions: [], message: null } }));
  };
  const removeValue = (v: string) => onChange({ ...filter, values: filter.values.filter((x) => x !== v) });

  return (
    <div ref={boxRef} className="relative">
      <div className="field flex min-h-[40px] flex-wrap items-center gap-1.5 py-1.5" onClick={() => setOpen(true)}>
        {filter.values.map((v) => {
          const r = checks[v];
          const tone = !r ? "border-line-strong bg-raised" :
            r.status === "exact" || r.status === "corrected" ? "border-ok/40 bg-ok/10" :
            r.status === "suggestions" ? "border-warn/50 bg-warn/10" : "border-bad/50 bg-bad/10";
          return (
            <span key={v} className={cx("inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs", tone)}>
              {r?.status === "corrected" && <Icon name="check" className="size-3 text-ok" />}
              {v}
              <button onClick={(e) => { e.stopPropagation(); removeValue(v); }} className="text-faint hover:text-white"><Icon name="x" className="size-3" /></button>
            </span>
          );
        })}
        {(multi || filter.values.length === 0) && (
          <input className="min-w-[120px] flex-1 bg-transparent text-sm outline-none placeholder:text-faint"
            placeholder={filter.values.length ? "Add another…" : `Type or pick a ${col.column.display_name.toLowerCase()}`}
            value={text} onFocus={() => setOpen(true)}
            onChange={(e) => { setText(e.target.value); setOpen(true); }}
            onKeyDown={(e) => {
              if (e.key === "Enter") { e.preventDefault(); addValue(options[0] && text && options[0].score >= 1 ? options[0].value : text); }
              if (e.key === "Backspace" && !text && filter.values.length) removeValue(filter.values[filter.values.length - 1]);
              if (e.key === "Escape") setOpen(false);
            }} />
        )}
      </div>

      {open && options.length > 0 && (
        <ul className="absolute z-20 mt-1 max-h-56 w-full overflow-y-auto rounded-lg border border-line-strong bg-raised py-1 shadow-xl shadow-black/50">
          {options.filter((o) => !filter.values.includes(o.value)).map((o) => (
            <li key={o.value}>
              <button className="flex w-full items-center justify-between px-3 py-1.5 text-left text-sm hover:bg-blue/15"
                      onMouseDown={(e) => { e.preventDefault(); addValue(o.value); }}>
                <span>{o.value}</span>
                <span className="text-xs text-faint">{o.frequency.toLocaleString("en-IN")} rows</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {filter.values.map((v) => {
        const r = checks[v];
        if (!r || r.status === "exact") return null;
        if (r.status === "corrected") return <p key={v} className="mt-1.5 text-xs text-ok">Corrected '{r.input}' → '{v}'</p>;
        if (r.status === "suggestions") return (
          <p key={v} className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-warn">
            <Icon name="alert" className="size-3.5" /> '{v}' isn't a known value. Did you mean
            {r.suggestions.map((s) => (
              <button key={s} onClick={() => replace(v, s)}
                className="rounded-md border border-warn/40 bg-warn/10 px-1.5 py-0.5 font-medium hover:bg-warn/20">{s}</button>
            ))}?
          </p>
        );
        return <p key={v} className="mt-1.5 text-xs text-bad">{r.message ?? `'${v}' not found`}</p>;
      })}
    </div>
  );
}

/** Numbers, dates, identifiers and free text: plain inputs, checked on blur. */
function PlainValues({ filter, col, onChange }: { filter: SpecFilter; col: ResolvedColumn; onChange: (f: SpecFilter) => void }) {
  const a = arity(filter.op);
  const n = a === "many" ? 1 : a;
  const [checks, setChecks] = useState<Record<number, VerifyResult>>({});
  const isDate = col.column.is_date;
  const isMulti = a === "many";

  async function check(i: number, raw: string) {
    if (!raw.trim() || isDate) return;
    try {
      const { results } = await api.verify(col.dataset.code, col.column.name, [raw]);
      setChecks((c) => ({ ...c, [i]: results[0] }));
    } catch { /* advisory */ }
  }

  const setValue = (i: number, v: string) => {
    if (isMulti) {
      onChange({ ...filter, values: v.split(",").map((s) => s.trim()).filter(Boolean) });
      return;
    }
    const values = Array.from({ length: n }, (_, j) => (j === i ? v : filter.values[j] ?? ""));
    onChange({ ...filter, values });
    setChecks((c) => { const { [i]: _drop, ...rest } = c; return rest; });
  };

  const placeholder = col.column.is_measure ? "e.g. 50000, 5 lakh, 1.2 cr"
    : col.column.format_regex ? `Format: ${col.column.sample_values?.[0] ?? col.column.format_regex}`
    : isMulti ? "Comma-separated values" : "Value";

  return (
    <div className="flex flex-wrap items-start gap-2">
      {Array.from({ length: n }, (_, i) => {
        const r = checks[i];
        return (
          <div key={i} className="min-w-[160px] flex-1">
            <input className={cx("field", r?.status === "invalid" && "border-bad/60")}
              type={isDate ? "date" : "text"} placeholder={i === 1 ? "and…" : placeholder}
              value={isMulti ? filter.values.join(", ") : filter.values[i] ?? ""}
              onChange={(e) => setValue(i, e.target.value)} onBlur={(e) => check(i, e.target.value)} />
            {r?.status === "valid" && col.column.is_measure && r.value && (
              <p className="mt-1 text-xs text-ok">= ₹{fmtNumber(r.value)}</p>
            )}
            {r?.status === "invalid" && <p className="mt-1 text-xs text-bad">{r.message}</p>}
          </div>
        );
      })}
    </div>
  );
}
