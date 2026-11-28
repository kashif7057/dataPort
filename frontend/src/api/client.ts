import type {
  CompileResult, DatasetDetail, DatasetSummary, Domain, FieldIssue, PreviewResult, QuerySpec, User,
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

  const res = await fetch(path, { ...init, headers });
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
};
