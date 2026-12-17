import { useMemo, useState } from "react";
import type { Column, DatasetDetail, QuerySpec } from "../api/types";
import { cx } from "../lib/cx";
import { colRef } from "../lib/spec";
import { Badge, Icon, SectionTitle } from "./ui";

export function ColumnBadges({ c }: { c: Column }) {
  return (
    <>
      {c.is_pii && <Badge tone="orange" title="Personal data: masked unless you have PII access"><Icon name="lock" className="size-3" />PII</Badge>}
      {c.is_date && <Badge tone="blue">date</Badge>}
      {c.is_measure && <Badge tone="blue">{c.unit ?? "amount"}</Badge>}
      {c.is_identifier && <Badge>id</Badge>}
    </>
  );
}

export function ColumnPicker({ spec, details, base, onToggle, onToggleJoin, onSetSelect, issues, onMissingColumn, summary, onSummary }: {
  summary?: boolean;                              // summarise (group & total) instead of listing rows
  onSummary?: (on: boolean) => void;
  onMissingColumn?: (dataset: string) => void;   // open "request new data" for a column in this dataset
  spec: QuerySpec;
  details: Record<string, DatasetDetail>;
  base: DatasetDetail;
  onToggle: (ref: string) => void;
  onToggleJoin: (code: string) => void;
  onSetSelect: (refs: string[]) => void;
  issues: string[];
}) {
  const [q, setQ] = useState("");
  const selected = new Set(spec.select);

  const groups = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return [spec.dataset, ...spec.joins]
      .map((code) => details[code])
      .filter(Boolean)
      .map((ds) => ({
        ds,
        cols: ds.columns.filter((c) =>
          !needle || `${c.display_name} ${c.name} ${c.description} ${c.synonyms.join(" ")}`.toLowerCase().includes(needle)),
      }));
  }, [q, spec.dataset, spec.joins, details]);

  const allRefs = groups.flatMap((g) => g.cols.map((c) => colRef(spec.dataset, g.ds.code, c.name)));

  return (
    <section className="card p-5">
      <SectionTitle right={onSummary ? (
        <div className="flex rounded-lg border border-line p-0.5 text-xs" role="radiogroup" aria-label="Output">
          {([[false, "List rows"], [true, "Summarise"]] as const).map(([v, label]) => (
            <button key={label} role="radio" aria-checked={!!summary === v} onClick={() => onSummary(v)}
              className={cx("rounded-md px-2.5 py-1 transition", !!summary === v ? "bg-blue text-on-primary" : "text-muted hover:text-fg")}>{label}</button>
          ))}
        </div>
      ) : <span className="text-xs text-muted">{spec.select.length} selected</span>}>
        <span className="flex items-center gap-2"><Icon name="table" className="text-blue-light" /> {summary ? "Data" : "Columns"}
          {!summary && <span className="text-xs font-normal text-muted">· {spec.select.length} selected</span>}</span>
      </SectionTitle>

      {base.joins.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <span className="text-xs text-muted">Add related data:</span>
          {base.joins.map((j) => {
            const on = spec.joins.includes(j.to_dataset);
            return (
              <button key={j.to_dataset} onClick={() => onToggleJoin(j.to_dataset)} title={j.description}
                className={cx("inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition",
                  on ? "border-blue bg-blue/15 text-blue-light" : "border-line text-muted hover:border-line-strong hover:text-fg")}>
                <Icon name={on ? "check" : "link"} className="size-3" /> {j.to_dataset_name}
              </button>
            );
          })}
        </div>
      )}

      {summary ? (
        <p className="text-sm text-muted">Summary mode: choose what to group by and total below. Related data added here can be grouped on.</p>
      ) : <>
      <div className="mb-3 flex gap-2">
        <div className="relative flex-1">
          <Icon name="search" className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-faint" />
          <input className="field pl-9" placeholder="Search columns, e.g. 'gst', 'amount', 'supplier'" value={q}
                 onChange={(e) => setQ(e.target.value)} />
        </div>
        <button className="text-xs text-blue-light hover:underline" onClick={() => onSetSelect([...new Set([...spec.select, ...allRefs])])}>Select all</button>
        <button className="text-xs text-muted hover:text-fg" onClick={() => onSetSelect([])}>Clear</button>
      </div>

      <div className="max-h-[360px] space-y-4 overflow-y-auto pr-1">
        {groups.map(({ ds, cols }) => (
          <div key={ds.code}>
            {spec.joins.length > 0 && <div className="label mb-2">{ds.name}</div>}
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {cols.map((c) => {
                const ref = colRef(spec.dataset, ds.code, c.name);
                const on = selected.has(ref);
                return (
                  <label key={ref} title={c.description + (c.sample_values?.length ? `\nExamples: ${c.sample_values.join(", ")}` : "")}
                    className={cx("flex cursor-pointer items-start gap-2.5 rounded-lg border px-3 py-2 transition",
                      on ? "border-blue/50 bg-blue/[0.07]" : "border-line hover:bg-raised")}>
                    <input type="checkbox" checked={on} onChange={() => onToggle(ref)} className="mt-0.5 accent-blue" />
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="text-sm">{c.display_name}</span>
                        <ColumnBadges c={c} />
                      </span>
                      <span className="mt-0.5 block truncate text-xs text-faint">
                        {c.sample_values?.length ? c.sample_values.slice(0, 3).join(" · ") : c.description}
                      </span>
                    </span>
                  </label>
                );
              })}
              {cols.length === 0 && (
                <p className="text-xs text-faint">
                  No matching columns.{" "}
                  {onMissingColumn && <button className="text-blue-light hover:underline" onClick={() => onMissingColumn(ds.code)}>Ask for it to be added</button>}
                </p>
              )}
            </div>
          </div>
        ))}
      </div>
      </>}
      {issues.map((m) => <p key={m} className="mt-3 text-xs text-bad">{m}</p>)}
      {onMissingColumn && (
        <button onClick={() => onMissingColumn(spec.dataset)} className="mt-3 flex items-center gap-1.5 text-xs text-muted transition hover:text-fg">
          <Icon name="plus" className="size-3.5" /> Missing a column? Ask the data team to add it
        </button>
      )}
    </section>
  );
}
