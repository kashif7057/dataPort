import type { Column, DatasetDetail, FilterOp, QuerySpec, SpecFilter, TimeRange } from "../api/types";

export function emptySpec(dataset: string, defaultDateColumn: string | null): QuerySpec {
  return {
    spec_version: 1,
    dataset,
    joins: [],
    select: [],
    filters: [],
    time_range: defaultDateColumn ? { preset: "current_fy", column: null } : null,
    sort: [],
    unmask: [],
    row_cap: 100_000,
    output: "csv",
  };
}

/** Column reference as the API expects: "column" on the base dataset, "dataset.column" on a joined one. */
export const colRef = (base: string, dataset: string, column: string) =>
  dataset === base ? column : `${dataset}.${column}`;

export interface ResolvedColumn {
  ref: string;
  dataset: DatasetDetail;
  column: Column;
}

/** Every column available to the spec: base dataset first, then joined datasets. */
export function availableColumns(spec: QuerySpec, details: Record<string, DatasetDetail>): ResolvedColumn[] {
  const out: ResolvedColumn[] = [];
  for (const code of [spec.dataset, ...spec.joins]) {
    const ds = details[code];
    if (!ds) continue;
    for (const c of ds.columns) out.push({ ref: colRef(spec.dataset, code, c.name), dataset: ds, column: c });
  }
  return out;
}

export function resolve(ref: string, spec: QuerySpec, details: Record<string, DatasetDetail>): ResolvedColumn | null {
  return availableColumns(spec, details).find((c) => c.ref === ref) ?? null;
}

const NUMERIC = new Set(["smallint", "integer", "bigint", "numeric", "real", "double precision"]);
const TEXT = new Set(["text", "character varying", "character"]);

export const OP_LABELS: Record<FilterOp, string> = {
  in: "is any of", not_in: "is none of", eq: "equals", neq: "not equal to",
  gte: "at least", lte: "at most", gt: "more than", lt: "less than",
  between: "between", contains: "contains", is_null: "is empty", not_null: "is not empty",
};

export function opsFor(c: Column): FilterOp[] {
  if (c.is_date) return ["between", "gte", "lte", "eq", "is_null", "not_null"];
  if (c.data_type === "boolean") return ["eq"];
  if (c.is_measure || (NUMERIC.has(c.data_type) && !c.is_identifier)) return ["gte", "lte", "between", "eq", "gt", "lt"];
  if (c.has_value_list) return ["in", "not_in", "eq", "neq", ...(TEXT.has(c.data_type) ? ["contains" as FilterOp] : []), "is_null", "not_null"];
  if (TEXT.has(c.data_type)) return ["eq", "in", "contains", "neq", "is_null", "not_null"];
  return ["eq", "in", "neq", "is_null", "not_null"];
}

export const arity = (op: FilterOp): number | "many" =>
  op === "in" || op === "not_in" ? "many" : op === "between" ? 2 : op === "is_null" || op === "not_null" ? 0 : 1;

export function newFilter(ref: string, c: Column): SpecFilter {
  return { column: ref, op: opsFor(c)[0], values: [] };
}

/** Values must match the operator's arity before the spec is sent. */
export function normalizeFilterValues(f: SpecFilter): string[] {
  const a = arity(f.op);
  if (a === 0) return [];
  if (a === "many") return f.values;
  return Array.from({ length: a }, (_, i) => f.values[i] ?? "");
}

/** Filters still being typed (empty values) are not sent to the API. */
export const isSummary = (spec: QuerySpec) => (spec.measures?.length ?? 0) > 0 || (spec.group_by?.length ?? 0) > 0;

/** Reference name the API uses for a measure (sort, filters on totals and windows point at it). */
export const measureRef = (m: { fn: string; column?: string | null; name?: string | null }) =>
  m.name || (!m.column ? "row_count" : `${m.fn}_${m.column.replace(".", "_")}`);

export function sendableSpec(spec: QuerySpec): QuerySpec {
  const filters = spec.filters
    .map((f) => ({ ...f, values: normalizeFilterValues(f) }))
    .filter((f) => {
      const a = arity(f.op);
      return a === 0 || (f.values.length > 0 && f.values.every((v) => v.trim() !== ""));
    });
  let time_range: TimeRange | null = spec.time_range;
  if (time_range?.preset === "custom" && !(time_range.start && time_range.end)) time_range = null;
  const unmask = (spec.unmask ?? []).filter((r) => spec.select.includes(r));
  if (isSummary(spec)) {
    const refs = new Set((spec.measures ?? []).map(measureRef));
    return {
      ...spec, filters, time_range, unmask: [], select: [],
      measure_filters: (spec.measure_filters ?? []).filter((f) => refs.has(f.measure) && f.values.every((v) => v.trim() !== "")),
      windows: (spec.windows ?? []).filter((w) => refs.has(w.measure)),
    };
  }
  return { ...spec, filters, time_range, unmask, group_by: [], measures: [], measure_filters: [], windows: [] };
}

/** Remove every reference to a dataset that is no longer joined. */
export function dropDatasetRefs(spec: QuerySpec, code: string): QuerySpec {
  const prefix = `${code}.`;
  return {
    ...spec,
    joins: spec.joins.filter((j) => j !== code),
    select: spec.select.filter((s) => !s.startsWith(prefix)),
    filters: spec.filters.filter((f) => !f.column.startsWith(prefix)),
    sort: spec.sort.filter((s) => !s.column.startsWith(prefix)),
    unmask: (spec.unmask ?? []).filter((s) => !s.startsWith(prefix)),
    group_by: (spec.group_by ?? []).filter((g) => !g.column.startsWith(prefix)),
    measures: (spec.measures ?? []).filter((m) => !m.column?.startsWith(prefix)),
    windows: (spec.windows ?? []).map((w) => ({ ...w, partition_by: (w.partition_by ?? []).filter((p) => !p.startsWith(prefix)) })),
    time_range: spec.time_range?.column?.startsWith(prefix) ? { ...spec.time_range, column: null } : spec.time_range,
  };
}
