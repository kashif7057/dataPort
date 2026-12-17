import type {
  AdminUser, ColumnPatch, Visibility, DataRequest, DataRequestIn, DataRequestStatus, DatasetPatch, HistoryEntry,
  ChatTurn, CompileResult, ExtractRequest, DatasetDetail, DatasetSummary, Domain, FieldIssue, PreviewResult, QuerySpec, User,
  ValueOption, VerifyResult,
} from "./types";

/** Error carrying the HTTP status and, for 422s, the per-field issues from the API. */
export class ApiError extends Error {
  status: number;
  issues: FieldIssue[];

  constructor(status: number, message: string, issues: FieldIssue[] = []) {
    super(message);
    this.status = status;
    this.issues = issues;
  }
}

let token: string | null = null;
let onUnauthorized: () => void = () => {};
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export function setToken(t: string | null) {
  token = t;
}

export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof URLSearchParams)) headers.set("Content-Type", "application/json");

  const res = await fetch(`${API_BASE_URL}${path}`, { ...init, headers });
  if (res.status === 401 && token) onUnauthorized();
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    let issues: FieldIssue[] = [];
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (Array.isArray(body.detail)) {
        // our 422s: [{field, message}]; FastAPI validation 422s: [{loc, msg}]
        issues = body.detail.map((d: { field?: string; message?: string; loc?: (string | number)[]; msg?: string }) => ({
          field: d.field ?? (d.loc ?? []).slice(1).join("."),
          message: d.message ?? d.msg ?? "Invalid value",
        }));
        message = issues.map((i) => i.message).join("; ");
      }
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, message, issues);
  }
  return res.json() as Promise<T>;
}

const post = <T>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
const patch = <T>(path: string, body: unknown) => request<T>(path, { method: "PATCH", body: JSON.stringify(body) });

/** Authenticated file download: fetch with the bearer token, then save the blob. */
async function saveFile(path: string, fallbackName: string) {
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(`${API_BASE_URL}${path}`, { headers });
  if (!res.ok) {
    let msg = `${res.status}`;
    try { msg = (await res.json()).detail ?? msg; } catch { /* ignore */ }
    throw new ApiError(res.status, msg);
  }
  const name = /filename="?([^";]+)"?/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string; expires_in: number }>("/api/auth/login", {
      method: "POST",
      body: new URLSearchParams({ username: email, password }),
    }),
  me: () => request<User>("/api/auth/me"),

  domains: () => request<Domain[]>("/api/catalog/domains"),
  datasets: (domain?: string) =>
    request<DatasetSummary[]>(`/api/catalog/datasets${domain ? `?domain=${encodeURIComponent(domain)}` : ""}`),
  dataset: (code: string) => request<DatasetDetail>(`/api/catalog/datasets/${encodeURIComponent(code)}`),
  values: (dataset: string, column: string, q: string, signal?: AbortSignal) =>
    request<ValueOption[]>(
      `/api/catalog/datasets/${encodeURIComponent(dataset)}/columns/${encodeURIComponent(column)}/values?limit=8&q=${encodeURIComponent(q)}`,
      { signal },
    ),
  verify: (dataset: string, column: string, values: string[]) =>
    post<{ results: VerifyResult[]; all_resolved: boolean }>(
      `/api/catalog/datasets/${encodeURIComponent(dataset)}/columns/${encodeURIComponent(column)}/verify`,
      { values },
    ),

  compile: (spec: QuerySpec) => post<CompileResult>("/api/query/compile", spec),
  preview: (spec: QuerySpec) => post<PreviewResult>("/api/query/preview", spec),

  newThread: () => post<{ thread_id: string }>("/api/chat/threads", {}),
  thread: (id: string) => request<ChatTurn>(`/api/chat/threads/${encodeURIComponent(id)}`),
  sendMessage: (id: string, text: string, spec: QuerySpec | null) =>
    post<ChatTurn>(`/api/chat/threads/${encodeURIComponent(id)}/messages`, { text, spec }),
  confirm: (id: string, spec: QuerySpec | null) =>
    post<ChatTurn>(`/api/chat/threads/${encodeURIComponent(id)}/confirm`, { spec }),

  submit: (spec: QuerySpec, nl_query?: string | null) => post<ExtractRequest>("/api/requests", { spec, nl_query }),
  myRequests: () => request<ExtractRequest[]>("/api/requests"),
  approvals: () => request<ExtractRequest[]>("/api/approvals"),
  approve: (id: string, note?: string) => post<ExtractRequest>(`/api/requests/${id}/approve`, { note: note || null }),
  reject: (id: string, note: string) => post<ExtractRequest>(`/api/requests/${id}/reject`, { note }),
  cancel: (id: string) => post<ExtractRequest>(`/api/requests/${id}/cancel`, {}),
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  insights: () => request<any>("/api/admin/insights"),

  download: (id: string, fallbackName: string) => saveFile(`/api/requests/${id}/download`, fallbackName),

  // new-data requests (any data user) and the admin console
  createDataRequest: (body: DataRequestIn) => post<DataRequest>("/api/dataset-requests", body),
  myDataRequests: () => request<DataRequest[]>("/api/dataset-requests"),
  allDataRequests: () => request<DataRequest[]>("/api/admin/dataset-requests"),
  updateDataRequest: (id: number, status: DataRequestStatus, admin_note: string | null) =>
    patch<DataRequest>(`/api/admin/dataset-requests/${id}`, { status, admin_note }),
  adminUsers: () => request<AdminUser[]>("/api/admin/users"),
  userVisibility: (userId: string) => request<Visibility[]>(`/api/admin/users/${userId}/visibility`),
  catalogHistory: () => request<HistoryEntry[]>("/api/admin/catalog/history"),
  patchDataset: (code: string, body: DatasetPatch) =>
    patch<{ changed: string[] }>(`/api/admin/catalog/datasets/${encodeURIComponent(code)}`, body),
  patchColumn: (code: string, column: string, body: ColumnPatch) =>
    patch<{ changed: string[]; stats_refresh_queued?: boolean }>(
      `/api/admin/catalog/datasets/${encodeURIComponent(code)}/columns/${encodeURIComponent(column)}`, body),
  refreshStats: () => post<{ queued: boolean }>("/api/admin/catalog/refresh-stats", {}),
  exportCatalog: () => saveFile("/api/admin/catalog/export", "catalog.yaml"),
};
