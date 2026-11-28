import { useMemo, useState } from "react";
import type { DatasetSummary } from "../api/types";
import { cx } from "../lib/cx";
import { fmtCount } from "../lib/format";
import { Badge, Icon } from "./ui";

export const SENSITIVITY_TONE = { internal: "neutral", confidential: "blue", restricted: "orange" } as const;

export function DatasetList({ datasets, selected, onSelect, loading }: {
  datasets: DatasetSummary[];
  selected: string | null;
  onSelect: (code: string) => void;
  loading: boolean;
}) {
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return needle
      ? datasets.filter((d) => `${d.name} ${d.description} ${d.code}`.toLowerCase().includes(needle))
      : datasets;
  }, [q, datasets]);

  return (
    <div className="flex h-full flex-col">
      <div className="relative mb-3">
        <Icon name="search" className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-faint" />
        <input className="field pl-9" placeholder="Search datasets" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="-mx-1 flex-1 space-y-1.5 overflow-y-auto px-1 pb-4">
        {loading && Array.from({ length: 4 }, (_, i) => <div key={i} className="h-[84px] animate-pulse rounded-xl bg-raised" />)}
        {!loading && shown.length === 0 && <p className="px-2 py-6 text-center text-sm text-muted">No datasets match.</p>}
        {shown.map((d) => (
          <button
            key={d.code}
            onClick={() => onSelect(d.code)}
            className={cx(
              "w-full rounded-xl border p-3 text-left transition",
              selected === d.code ? "border-blue/60 bg-blue/10" : "border-transparent hover:border-line hover:bg-surface",
            )}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-sm font-medium">{d.name}</span>
              <Badge tone={SENSITIVITY_TONE[d.sensitivity_level]}>{d.sensitivity_level}</Badge>
            </div>
            <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted">{d.description}</p>
            <div className="mt-2 flex gap-3 text-[11px] text-faint">
              <span>{fmtCount(d.row_count)} rows</span>
              <span>{d.column_count} cols</span>
              <span>{d.refresh_frequency}</span>
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}
