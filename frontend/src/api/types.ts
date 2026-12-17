// Mirrors the FastAPI response models (backend/app/schemas.py, app/api/query.py).

export type Role = "analyst" | "approver" | "admin";

export interface User {
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  domains: { code: string; name: string }[];
}

export interface Domain {
  code: string;
  name: string;
  description: string;
  dataset_count: number;
}

export interface DatasetSummary {
  code: string;
  name: string;
  description: string;
  domain: string;
  domain_name: string;
  owner: string;
  source_system: string;
  refresh_frequency: string;
  sensitivity_level: "internal" | "confidential" | "restricted";
  default_date_column: string | null;
  row_count: number | null;
  column_count: number;
  stats_refreshed_at: string | null;
}

export interface Column {
  name: string;
  display_name: string;
  description: string;
  data_type: string;
  is_dimension: boolean;
  is_measure: boolean;
  is_date: boolean;
  is_pii: boolean;
  is_identifier: boolean;
  format_regex: string | null;
  unit: string | null;
  synonyms: string[];
  cardinality: number | null;
  null_fraction: number | null;
  sample_values: string[] | null;
  has_value_list: boolean;
}

export interface Join {
  join_id: number;
  to_dataset: string;
  to_dataset_name: string;
  from_column: string;
  to_column: string;
  cardinality: string;
  description: string;
}

export interface DatasetDetail extends DatasetSummary {
  columns: Column[];
  joins: Join[];
}

export interface ValueOption {
  value: string;
  frequency: number;
  score: number;
}

export type VerifyStatus = "exact" | "corrected" | "suggestions" | "not_found" | "valid" | "invalid" | "unchecked";

export interface VerifyResult {
  input: string;
  status: VerifyStatus;
  value: string | null;
  suggestions: string[];
  message: string | null;
}

// ---- Query Spec (backend/app/query/spec.py)
export type FilterOp =
  | "eq" | "neq" | "in" | "not_in" | "between" | "gte" | "lte" | "gt" | "lt"
  | "contains" | "is_null" | "not_null";

export interface SpecFilter {
  column: string;
  op: FilterOp;
  values: string[];
}

export type TimePreset =
  | "last_7d" | "last_30d" | "prev_month" | "current_month" | "current_quarter"
  | "prev_quarter" | "current_fy" | "prev_fy" | "custom";

export interface TimeRange {
  column?: string | null;
  preset: TimePreset;
  start?: string | null;
  end?: string | null;
}

export interface QuerySpec {
  spec_version: 1;
  dataset: string;
  joins: string[];
  select: string[];
  filters: SpecFilter[];
  time_range: TimeRange | null;
  sort: { column: string; direction: "asc" | "desc" }[];
  unmask?: string[];                 // personal-data columns asked to be unmasked (needs approval without a PII grant)
  // summaries (leave select empty): totals grouped by keys, filters on totals, window calculations
  group_by?: GroupKey[];
  measures?: Measure[];
  measure_filters?: MeasureFilter[];
  windows?: WindowCalc[];
  row_cap: number;
  output: "csv" | "xlsx";
}

export type Grain = "day" | "week" | "month" | "quarter" | "year" | "fy";
export type AggFn = "sum" | "count" | "count_distinct" | "avg" | "min" | "max";
export type WindowFn = "rank" | "dense_rank" | "row_number" | "running_total" | "share_of_total"
  | "change_vs_previous" | "pct_change_vs_previous" | "moving_avg_3";
export interface GroupKey { column: string; grain?: Grain | null }
export interface Measure { fn: AggFn; column?: string | null; name?: string | null }
export interface MeasureFilter { measure: string; op: "eq" | "gte" | "lte" | "gt" | "lt" | "between"; values: string[] }
export interface WindowCalc {
  fn: WindowFn; measure: string; partition_by?: string[]; order?: "asc" | "desc"; top?: number | null; name?: string | null;
}

export interface OutputColumn {
  header: string;
  dataset: string;
  column: string;
  masked: boolean;
}

export interface CompileResult {
  sql: string;
  spec_hash: string;
  sql_hash: string;
  columns: OutputColumn[];
  datasets: string[];
  summary: string[];
  warnings: string[];
  row_cap: number;
  time_window: [string, string] | null;
  approval_reasons: string[];
  is_summary?: boolean;
}

export interface PreviewResult extends CompileResult {
  rows: (string | number | boolean | null)[][];
  row_estimate: { count: number | null; exceeds_cap: boolean; timed_out: boolean; scanned?: number | null };
  needs_approval: boolean;
}

export interface FieldIssue {
  field: string;
  message: string;
}

// ---- Chat (backend/app/api/chat.py)
export type ChatStatus = "" | "ready" | "answered" | "needs_clarification" | "confirmed";

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ChatTurn {
  thread_id: string;
  status: ChatStatus;
  reply: string;
  spec: QuerySpec | null;
  compiled: CompileResult | null;
  messages: ChatMessage[];
  request?: SubmittedRef | null;
}

// ---- Extract requests (backend/app/api/requests.py)
export type RequestStatus =
  | "pending_approval" | "approved" | "rejected" | "queued" | "running" | "completed" | "failed" | "expired" | "draft" | "confirmed";

export interface ExtractRequest {
  request_id: string;
  request_no: number;
  reference: string;
  status: RequestStatus;
  dataset: string | null;
  dataset_name: string | null;
  domain: string | null;
  nl_query: string | null;
  requester_name: string;
  requester_email: string;
  needs_approval: boolean;
  approval_reasons: string[];
  approver_name: string | null;
  approved_at: string | null;
  rejection_note: string | null;
  estimated_rows: number | null;
  row_count: number | null;
  file_size_bytes: number | null;
  download_expires_at: string | null;
  download_count: number;
  error_message: string | null;
  generated_sql: string | null;
  query_spec: QuerySpec | null;
  created_at: string;
  completed_at: string | null;
  can_download: boolean;
}

export interface SubmittedRef {
  request_id: string;
  reference: string;
  status: RequestStatus;
  approval_reasons: string[];
}

// ---- Phase 7: new-data requests and the admin console
export type DataRequestStatus = "open" | "in_progress" | "done" | "declined";

export type DataRequestKind = "dataset" | "column";

export interface DataRequest {
  dataset_request_id: number;
  kind: DataRequestKind;
  dataset_code: string | null;           // column requests: the dataset it should be added to
  dataset_name: string | null;
  title: string;
  description: string;
  justification: string | null;
  example_columns: string | null;
  status: DataRequestStatus;
  admin_note: string | null;
  domain_name: string | null;
  requester_name: string;
  requester_email: string;
  handled_by_name: string | null;
  created_at: string;
  updated_at: string;
}

export interface DataRequestIn {
  kind: DataRequestKind;
  dataset?: string | null;
  title: string;
  description: string;
  domain?: string | null;
  justification?: string | null;
  example_columns?: string | null;
}

export interface AdminUser {
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  domains: string[];
  pii_datasets: string[];
  row_policies: RowPolicy[];
  last_login: string | null;
  extracts: number;
}

export interface HistoryEntry {
  history_id: number;
  object_type: "dataset" | "column";
  object_key: string;
  change: { before: Record<string, unknown>; after: Record<string, unknown> };
  changed_by: string;
  changed_at: string;
}

export type ColumnPatch = Partial<Pick<Column,
  "display_name" | "synonyms" | "unit" | "format_regex" | "is_dimension" | "is_measure" | "is_date" | "is_pii" | "is_identifier">>
  & { business_description?: string };

export type DatasetPatch = Partial<Pick<DatasetSummary, "name" | "description" | "owner" | "refresh_frequency" | "sensitivity_level">>;

export interface RowPolicy {
  dataset: string;
  dataset_name: string;
  column: string;
  column_name: string | null;
  description: string;
  allowed_values: string[];
}

export interface Visibility {
  dataset: string;
  dataset_name: string;
  visible: number | null;    // null = timed out
  total: number | null;
  filtered: boolean;         // a row-level policy applies
}
