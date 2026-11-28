import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import type {
  CompileResult, DatasetDetail, DatasetSummary, FieldIssue, PreviewResult, QuerySpec, User,
} from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useDebounced } from "../hooks/useDebounced";
import { cx } from "../lib/cx";
import { fmtCount, relativeTime } from "../lib/format";
import { dropDatasetRefs, emptySpec, sendableSpec } from "../lib/spec";
import { ApprovalsPage } from "./ApprovalsPage";
import { ChatPanel } from "./ChatPanel";
import { ColumnPicker } from "./ColumnPicker";
import { DatasetList, SENSITIVITY_TONE } from "./DatasetList";
import { FilterEditor } from "./FilterEditor";
import { RequestsPage } from "./RequestsPage";
import { ReviewPanel } from "./ReviewPanel";
import { TimeAndSort } from "./TimeAndSort";
import { Badge, Button, Icon, Logo } from "./ui";

/** Sensible starting selection: business-readable columns (numbers, names, status, amounts), not raw ids or PII. */
const USEFUL = /(number|name|code|status|category|total|net_amount|net_pay|gross_pay|account|debit|credit|mode|region|department)/;
function defaultSelect(ds: DatasetDetail): string[] {
  const picked = ds.columns
    .filter((c) => !c.is_pii && !c.name.endsWith("_id") && (c.name === ds.default_date_column || (!c.is_date && USEFUL.test(c.name))))
    .slice(0, 6)
    .map((c) => c.name);
  return picked.length ? picked : ds.columns.filter((c) => !c.is_pii).slice(0, 5).map((c) => c.name);
}

type View = "build" | "requests" | "approvals";

function initialView(): { view: View; highlight: string | null } {
  const q = new URLSearchParams(window.location.search);
  if (q.get("request")) return { view: "requests", highlight: q.get("request") };
  if (q.get("view") === "approvals") return { view: "approvals", highlight: null };
  if (q.get("view") === "requests") return { view: "requests", highlight: null };
  return { view: "build", highlight: null };
}

export function Workspace({ user }: { user: User }) {
  const { logout } = useAuth();
  const [{ view, highlight }, setNav] = useState(initialView);
  const go = (v: View, h: string | null = null) => {
    setNav({ view: v, highlight: h });
    window.history.replaceState(null, "", v === "build" ? "/" : v === "approvals" ? "/?view=approvals" : h ? `/?request=${h}` : "/?view=requests");
  };
  const isApprover = user.role === "approver" || user.role === "admin";
  const [pendingCount, setPendingCount] = useState(0);
  const refreshPending = useCallback(() => {
    if (isApprover) api.approvals().then((xs) => setPendingCount(xs.length)).catch(() => {});
  }, [isApprover]);
  useEffect(() => {
    refreshPending();
    const t = setInterval(refreshPending, 30000);
    return () => clearInterval(t);
  }, [refreshPending]);
  const [submitting, setSubmitting] = useState(false);
  const [domain, setDomain] = useState(user.domains[0]?.code ?? "");
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [loadingDatasets, setLoadingDatasets] = useState(true);
  const [details, setDetails] = useState<Record<string, DatasetDetail>>({});
  const [spec, setSpecRaw] = useState<QuerySpec | null>(null);
  // who last shaped the spec: an untouched default isn't sent to the assistant as "current"
  const [origin, setOrigin] = useState<"default" | "user" | "assistant">("default");
  const [flash, setFlash] = useState(false);
  const pendingSpec = useRef<QuerySpec | null>(null);
  const setSpec = (s: QuerySpec) => { setSpecRaw(s); setOrigin("user"); };

  const [compiled, setCompiled] = useState<CompileResult | null>(null);
  const [issues, setIssues] = useState<FieldIssue[]>([]);
  const [compiling, setCompiling] = useState(false);
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadDetail = useCallback(async (code: string): Promise<DatasetDetail> => {
    if (details[code]) return details[code];
    const d = await api.dataset(code);
    setDetails((m) => ({ ...m, [code]: d }));
    return d;
  }, [details]);

  const selectDataset = useCallback(async (code: string) => {
    try {
      const d = await loadDetail(code);
      setSpecRaw({ ...emptySpec(code, d.default_date_column), select: defaultSelect(d) });
      setOrigin("default");
      setPreview(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [loadDetail]);

  // domain -> dataset cards -> open the first one
  useEffect(() => {
    if (!domain) return;
    setLoadingDatasets(true);
    api.datasets(domain)
      .then((list) => {
        setDatasets(list);
        const pending = pendingSpec.current;
        if (pending && list.some((d) => d.code === pending.dataset)) {
          pendingSpec.current = null;
          setSpecRaw(pending);
          setOrigin("assistant");
          return;
        }
        // open the first dataset that has dates (fact tables are what people extract most)
        const first = list.find((d) => d.default_date_column) ?? list[0];
        if (first) selectDataset(first.code);
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoadingDatasets(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [domain]);

  // Live compile: debounced, and stale responses are ignored.
  const sendable = useMemo(() => (spec ? sendableSpec(spec) : null), [spec]);
  const key = useDebounced(JSON.stringify(sendable), 350);
  const seq = useRef(0);
  useEffect(() => {
    setPreview(null);
    const s: QuerySpec | null = JSON.parse(key);
    if (!s) return;
    if (s.select.length === 0) {
      setCompiled(null);
      setIssues([{ field: "select", message: "Pick at least one column." }]);
      return;
    }
    const mine = ++seq.current;
    setCompiling(true);
    api.compile(s)
      .then((r) => { if (mine === seq.current) { setCompiled(r); setIssues([]); } })
      .catch((e) => {
        if (mine !== seq.current) return;
        if (e instanceof ApiError && e.status === 422) setIssues(e.issues.length ? e.issues : [{ field: "spec", message: e.message }]);
        else setError(e.message);
      })
      .finally(() => { if (mine === seq.current) setCompiling(false); });
  }, [key]);

  async function runPreview() {
    if (!sendable) return;
    setPreviewing(true);
    try {
      setPreview(await api.preview(sendable));
      setIssues([]);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) setIssues(e.issues);
      else setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPreviewing(false);
    }
  }

  /** Apply a spec produced by the assistant: load metadata, switch domain if needed, highlight. */
  async function applyAssistantSpec(next: QuerySpec) {
    try {
      const [base] = await Promise.all([next.dataset, ...next.joins].map((c) => loadDetail(c)));
      setPreview(null);
      setFlash(true);
      setTimeout(() => setFlash(false), 2500);
      if (base.domain !== domain) {
        pendingSpec.current = next;          // applied once that domain's datasets have loaded
        setDomain(base.domain);
      } else {
        setSpecRaw(next);
        setOrigin("assistant");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function submitRequest() {
    if (!sendable) return;
    setSubmitting(true);
    try {
      const r = await api.submit(sendable);
      go("requests", r.request_id);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) setIssues(e.issues);
      else setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  }

  async function toggleJoin(code: string) {
    if (!spec) return;
    if (spec.joins.includes(code)) {
      setSpec(dropDatasetRefs(spec, code));
      return;
    }
    await loadDetail(code);
    setSpecRaw((s) => (s ? { ...s, joins: [...s.joins, code] } : s));
    setOrigin("user");
  }

  // route API issues to the section they belong to
  const filterIssues: Record<number, string[]> = {};
  const columnIssues: string[] = [];
  const timeIssues: string[] = [];
  for (const i of issues) {
    const m = i.field.match(/^filters\[?\.?(\d+)/);
    if (m) (filterIssues[+m[1]] ??= []).push(i.message);
    else if (i.field.startsWith("select") || i.field.startsWith("joins")) columnIssues.push(i.message);
    else if (i.field.startsWith("time_range")) timeIssues.push(i.message);
  }

  const base = spec ? details[spec.dataset] : null;

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-6 border-b border-line px-5 py-3">
        <Logo />
        <nav className="flex gap-1 rounded-xl border border-line p-1">
          {([["build", "Build request"], ["requests", "My requests"], ...(isApprover ? [["approvals", "Approvals"]] : [])] as [View, string][]).map(([v, label]) => (
            <button key={v} onClick={() => go(v)}
              className={cx("inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm transition",
                view === v ? "bg-raised text-white" : "text-muted hover:text-white")}>
              {label}
              {v === "approvals" && pendingCount > 0 && (
                <span className="grid min-w-5 place-items-center rounded-full bg-orange px-1.5 text-[11px] font-semibold text-ink">{pendingCount}</span>
              )}
            </button>
          ))}
        </nav>
        {view === "build" && user.domains.length > 1 && (
          <nav className="flex gap-1">
            {user.domains.map((d) => (
              <button key={d.code} onClick={() => setDomain(d.code)}
                className={cx("rounded-lg px-3 py-1.5 text-sm transition",
                  domain === d.code ? "text-white underline decoration-blue decoration-2 underline-offset-8" : "text-muted hover:text-white")}>
                {d.name}
              </button>
            ))}
          </nav>
        )}
        <div className="ml-auto flex items-center gap-3">
          <div className="text-right leading-tight">
            <div className="text-sm font-medium">{user.full_name}</div>
            <div className="text-[11px] text-muted">{user.email}</div>
          </div>
          <Badge tone={user.role === "admin" ? "orange" : "blue"}>{user.role}</Badge>
          <Button variant="ghost" className="px-2" onClick={logout} title="Sign out"><Icon name="logout" /></Button>
        </div>
      </header>

      {error && (
        <div className="flex items-center gap-2 border-b border-bad/30 bg-bad/10 px-5 py-2 text-sm text-bad">
          <Icon name="alert" /> {error}
          <button className="ml-auto text-xs underline" onClick={() => setError(null)}>Dismiss</button>
        </div>
      )}

      {view === "requests" && <main className="min-h-0 flex-1 overflow-y-auto"><RequestsPage highlight={highlight} /></main>}
      {view === "approvals" && <main className="min-h-0 flex-1 overflow-y-auto"><ApprovalsPage onChanged={refreshPending} /></main>}

      <div className={cx("min-h-0 flex-1", view === "build" ? "flex" : "hidden")}>
        <aside className="hidden w-72 shrink-0 border-r border-line p-4 md:block">
          <div className="label">Datasets</div>
          <DatasetList datasets={datasets} selected={spec?.dataset ?? null} onSelect={selectDataset} loading={loadingDatasets} />
        </aside>

        <main className="min-w-0 flex-1 overflow-y-auto">
          {spec && base ? (
            <div className="mx-auto max-w-5xl space-y-5 p-6">
              {flash && (
                <div className="flex items-center gap-2 rounded-xl border border-blue/40 bg-blue/10 px-4 py-2.5 text-sm text-blue-light">
                  <Icon name="sparkle" /> The assistant filled in this request. Review it below, edit anything, then confirm in the chat.
                </div>
              )}
              <section className={cx("glow card p-6 transition", flash && "ring-2 ring-blue/50")}>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={SENSITIVITY_TONE[base.sensitivity_level]}>{base.sensitivity_level}</Badge>
                  <Badge>{base.domain_name}</Badge>
                </div>
                <h1 className="mt-3 text-3xl font-semibold tracking-tight">{base.name}</h1>
                <p className="mt-2 max-w-3xl text-muted">{base.description}</p>
                <dl className="mt-5 grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
                  {[
                    ["Rows", fmtCount(base.row_count)],
                    ["Owner", base.owner],
                    ["Source", base.source_system],
                    ["Refreshed", `${base.refresh_frequency} · ${relativeTime(base.stats_refreshed_at)}`],
                  ].map(([k, v]) => (
                    <div key={k}><dt className="text-xs text-faint">{k}</dt><dd className="mt-0.5 truncate">{v}</dd></div>
                  ))}
                </dl>
              </section>

              <ColumnPicker spec={spec} details={details} base={base} issues={columnIssues}
                onToggle={(ref) => setSpec({ ...spec, select: spec.select.includes(ref) ? spec.select.filter((x) => x !== ref) : [...spec.select, ref] })}
                onSetSelect={(refs) => setSpec({ ...spec, select: refs })}
                onToggleJoin={toggleJoin} />

              <FilterEditor spec={spec} details={details} issues={filterIssues}
                onChange={(filters) => setSpec({ ...spec, filters })} />

              <TimeAndSort spec={spec} details={details} timeIssues={timeIssues}
                onTime={(time_range) => setSpec({ ...spec, time_range })}
                onSort={(sort) => setSpec({ ...spec, sort })}
                onRowCap={(row_cap) => setSpec({ ...spec, row_cap })} />

              <ReviewPanel compiled={compiled} compiling={compiling} preview={preview} previewing={previewing}
                issues={issues} details={details} onPreview={runPreview}
                canPreview={!!sendable && sendable.select.length > 0 && issues.length === 0}
                onSubmit={submitRequest} submitting={submitting} />
            </div>
          ) : (
            <div className="grid h-full place-items-center text-muted">
              {loadingDatasets ? "Loading…" : "Pick a dataset to start."}
            </div>
          )}
        </main>

        <div className="hidden w-[360px] shrink-0 border-l border-line bg-surface/40 xl:block">
          <ChatPanel userId={user.user_id} onSpec={applyAssistantSpec} onSubmitted={(id) => go("requests", id)}
            getSpec={() => (spec && origin !== "default" ? sendableSpec(spec) : null)} />
        </div>
      </div>
    </div>
  );
}
