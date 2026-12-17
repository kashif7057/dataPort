import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { api, ApiError } from "../api/client";
import type { CompileResult, DatasetDetail, DatasetSummary, FieldIssue, PreviewResult, QuerySpec, User } from "../api/types";
import { useDebounced } from "../hooks/useDebounced";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { cx } from "../lib/cx";
import { fmtCount, relativeTime } from "../lib/format";
import { dropDatasetRefs, emptySpec, isSummary, measureRef, resolve, sendableSpec } from "../lib/spec";
import { load, save } from "../lib/storage";
import { ChatPanel } from "./ChatPanel";
import { ColumnPicker } from "./ColumnPicker";
import { NewDataRequestModal } from "./DataRequests";
import { DatasetList, SENSITIVITY_TONE } from "./DatasetList";
import { FilterEditor } from "./FilterEditor";
import { ReviewPanel } from "./ReviewPanel";
import { SummaryEditor } from "./SummaryEditor";
import { TimeAndSort } from "./TimeAndSort";
import { Badge, Icon, IconButton } from "./ui";

/** Sensible starting selection: business-readable columns (numbers, names, status, amounts), not raw ids or PII. */
const USEFUL = /(number|name|code|status|category|total|net_amount|net_pay|gross_pay|account|debit|credit|mode|region|department)/;
function defaultSelect(ds: DatasetDetail): string[] {
  const picked = ds.columns
    .filter((c) => !c.is_pii && !c.name.endsWith("_id") && (c.name === ds.default_date_column || (!c.is_date && USEFUL.test(c.name))))
    .slice(0, 6)
    .map((c) => c.name);
  return picked.length ? picked : ds.columns.filter((c) => !c.is_pii).slice(0, 5).map((c) => c.name);
}

/** Desktop panel layout, remembered per browser. */
interface Layout {
  sidebar: boolean;                          // dataset list expanded (else a thin rail)
  chat: "panel" | "hidden" | "full";         // assistant beside the editor, closed, or full screen
  chatWidth: number;
  focus: boolean;                            // editor only
}
const LAYOUT_KEY = "dataport.layout";
const DEFAULT_LAYOUT: Layout = { sidebar: window.innerWidth >= 1280, chat: "panel", chatWidth: 380, focus: false };
const CHAT_MIN = 320;
type MobileTab = "datasets" | "request" | "assistant";

export function BuildView({ user, active, onSubmitted }: {
  user: User;
  active: boolean;                              // the build view is the one on screen
  onSubmitted: (requestId: string) => void;
}) {
  const desktop = useMediaQuery("(min-width: 1024px)");
  const [layout, setLayoutRaw] = useState<Layout>(() => ({ ...load(LAYOUT_KEY, DEFAULT_LAYOUT), focus: false }));
  const setLayout = (patch: Partial<Layout>) => setLayoutRaw((l) => {
    const next = { ...l, ...patch };
    save(LAYOUT_KEY, { ...next, focus: false });
    return next;
  });
  const [tab, setTab] = useState<MobileTab>("request");
  const [dragging, setDragging] = useState(false);
  const [askingData, setAskingData] = useState<null | { kind: "dataset" | "column"; dataset?: string }>(null);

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

  // Escape leaves focus mode / full-screen chat
  useEffect(() => {
    if (!active) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || document.querySelector("[role=dialog]")) return;
      setLayoutRaw((l) => (l.focus ? { ...l, focus: false } : l.chat === "full" ? { ...l, chat: "panel" } : l));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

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
    if (s.select.length === 0 && !isSummary(s)) {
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
      onSubmitted(r.request_id);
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

  // ---- chat panel resizing (pointer + keyboard)
  const maxChat = () => Math.max(CHAT_MIN, Math.min(760, window.innerWidth - (layout.sidebar ? 272 : 56) - 440));
  function onResizeMove(e: PointerEvent<HTMLDivElement>) {
    if (!dragging) return;
    setLayoutRaw((l) => ({ ...l, chatWidth: Math.round(Math.min(maxChat(), Math.max(CHAT_MIN, window.innerWidth - e.clientX))) }));
  }
  function onResizeKey(e: KeyboardEvent<HTMLDivElement>) {
    const d = e.key === "ArrowLeft" ? 32 : e.key === "ArrowRight" ? -32 : 0;
    if (d) { e.preventDefault(); setLayout({ chatWidth: Math.min(maxChat(), Math.max(CHAT_MIN, layout.chatWidth + d)) }); }
  }

  // route API issues to the section they belong to
  const summaryMode = !!spec && isSummary(spec);
  const filterIssues: Record<number, string[]> = {};
  const columnIssues: string[] = [];
  const summaryIssues: string[] = [];
  const timeIssues: string[] = [];
  for (const i of issues) {
    const m = i.field.match(/^filters\[?\.?(\d+)/);
    if (m) (filterIssues[+m[1]] ??= []).push(i.message);
    else if (i.field.startsWith("select") || i.field.startsWith("joins")) columnIssues.push(i.message);
    else if (i.field.startsWith("time_range")) timeIssues.push(i.message);
    else if ((/^(group_by|measures|measure_filters|windows)/.test(i.field) || (summaryMode && i.field.startsWith("sort"))) || (summaryMode && i.field === "spec")) summaryIssues.push(i.message);
  }

  const base = spec ? details[spec.dataset] : null;
  const lastSelect = useRef<string[]>([]);

  /** Rows <-> summary. Going to a summary starts from something useful: the main amount by month. */
  function setSummaryMode(on: boolean) {
    if (!spec || !base || on === summaryMode) return;
    if (on) {
      lastSelect.current = spec.select;
      const measuresCols = base.columns.filter((c) => c.is_measure && !c.is_pii);
      const amount = ["total_amount", "net_amount", "net_pay", "debit"].map((n) => measuresCols.find((c) => c.name === n)).find(Boolean)
        ?? measuresCols[0];
      const date = base.default_date_column;
      setSpec({ ...spec, select: [], unmask: [], sort: [], windows: [], measure_filters: [],
        measures: amount ? [{ fn: "sum", column: amount.name }, { fn: "count" }] : [{ fn: "count" }],
        group_by: date ? [{ column: date, grain: "month" }] : [] });
    } else {
      setSpec({ ...spec, select: lastSelect.current.length ? lastSelect.current : defaultSelect(base), sort: [],
        group_by: [], measures: [], windows: [], measure_filters: [] });
    }
  }
  const sortOptions = summaryMode && spec ? [
    ...(spec.group_by ?? []).map((k) => ({ ref: k.column, label: resolve(k.column, spec, details)?.column.display_name ?? k.column })),
    ...(spec.measures ?? []).map((m) => ({ ref: measureRef(m), label: m.fn === "count" ? "Rows" : `${m.fn} of ${resolve(m.column ?? "", spec, details)?.column.display_name ?? m.column}` })),
    ...(spec.windows ?? []).map((w) => ({ ref: w.name || `${w.fn}_${w.measure}`, label: `${w.fn.replace(/_/g, " ")} (${w.measure})` })),
  ] : undefined;
  const chatFull = desktop && layout.chat === "full";
  const showSidebar = desktop ? !layout.focus && !chatFull : tab === "datasets";
  const showEditor = desktop ? !chatFull : tab === "request";
  const showChat = desktop ? !layout.focus && layout.chat !== "hidden" : tab === "assistant";

  const domainSwitch = user.domains.length > 1 && (
    <div className="mb-3 flex rounded-xl border border-line p-1">
      {user.domains.map((d) => (
        <button key={d.code} onClick={() => setDomain(d.code)}
          className={cx("flex-1 rounded-lg px-2 py-1 text-sm transition", domain === d.code ? "bg-raised text-fg" : "text-muted hover:text-fg")}>
          {d.name}
        </button>
      ))}
    </div>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      {error && (
        <div className="flex items-center gap-2 border-b border-bad/30 bg-bad/10 px-4 py-2 text-sm text-bad">
          <Icon name="alert" /> <span className="min-w-0 flex-1">{error}</span>
          <button className="text-xs underline" onClick={() => setError(null)}>Dismiss</button>
        </div>
      )}
      {askingData && <NewDataRequestModal domains={user.domains} defaultDomain={domain} initialKind={askingData.kind}
        initialDataset={askingData.dataset} onClose={() => setAskingData(null)} />}

      <div className={cx("flex min-h-0 flex-1", dragging && "select-none")}>
        {/* datasets */}
        <aside className={cx("shrink-0 border-line", !showSidebar ? "hidden" : desktop ? cx("border-r", layout.sidebar ? "w-68" : "w-14") : "flex-1")}>
          {desktop && !layout.sidebar ? (
            <div className="flex h-full flex-col items-center gap-2 py-3">
              <IconButton icon="sidebar" title="Show datasets" onClick={() => setLayout({ sidebar: true })} />
              <div className="mt-2 flex flex-col gap-1">
                {datasets.map((d) => (
                  <button key={d.code} title={d.name} onClick={() => selectDataset(d.code)}
                    className={cx("grid size-9 place-items-center rounded-lg text-[11px] font-semibold transition",
                      spec?.dataset === d.code ? "bg-blue/20 text-blue-light" : "text-muted hover:bg-raised hover:text-fg")}>
                    {d.name.split(" ").map((w) => w[0]).join("").slice(0, 2)}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="flex h-full flex-col p-4">
              <div className="mb-2 flex items-center justify-between">
                <div className="label mb-0">Datasets</div>
                {desktop && <IconButton icon="sidebar" title="Collapse" onClick={() => setLayout({ sidebar: false })} />}
              </div>
              {domainSwitch}
              <div className="min-h-0 flex-1">
                <DatasetList datasets={datasets} selected={spec?.dataset ?? null} loading={loadingDatasets}
                  onSelect={(c) => { selectDataset(c); if (!desktop) setTab("request"); }} />
              </div>
              <button onClick={() => setAskingData({ kind: "dataset" })}
                className="mt-2 flex items-center gap-2 rounded-xl border border-dashed border-line-strong px-3 py-2.5 text-left text-xs text-muted transition hover:border-blue/50 hover:text-fg">
                <Icon name="plus" className="size-3.5" /> Can't find it? Request new data
              </button>
            </div>
          )}
        </aside>

        {/* request editor */}
        <main className={cx("relative min-w-0 flex-1 overflow-y-auto", !showEditor && "hidden")}>
          {desktop && (
            <div className="sticky top-0 z-10 flex items-center gap-1 border-b border-line bg-ink/85 px-3 py-1.5 backdrop-blur">
              {!layout.focus && !layout.sidebar && <span className="text-xs text-faint">{base?.name}</span>}
              <div className="ml-auto flex items-center gap-1">
                <IconButton icon="focus" title={layout.focus ? "Exit focus mode (Esc)" : "Focus mode: editor only"} active={layout.focus}
                  onClick={() => setLayoutRaw((l) => ({ ...l, focus: !l.focus }))} />
                {!layout.focus && (
                  <IconButton icon="chat" title={layout.chat === "hidden" ? "Show assistant" : "Hide assistant"} active={layout.chat !== "hidden"}
                    onClick={() => setLayout({ chat: layout.chat === "hidden" ? "panel" : "hidden" })} />
                )}
              </div>
            </div>
          )}
          {spec && base ? (
            <div className={cx("mx-auto space-y-5 p-4 sm:p-6", layout.focus && desktop ? "max-w-6xl" : "max-w-5xl")}>
              {flash && (
                <div className="flex items-center gap-2 rounded-xl border border-blue/40 bg-blue/10 px-4 py-2.5 text-sm text-blue-light">
                  <Icon name="sparkle" /> The assistant filled in this request. Review it below, edit anything, then confirm in the chat.
                </div>
              )}
              <section className={cx("glow card p-5 transition sm:p-6", flash && "ring-2 ring-blue/50")}>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={SENSITIVITY_TONE[base.sensitivity_level]}>{base.sensitivity_level}</Badge>
                  <Badge>{base.domain_name}</Badge>
                </div>
                <h1 className="mt-3 text-2xl font-semibold tracking-tight sm:text-3xl">{base.name}</h1>
                <p className="mt-2 max-w-3xl text-sm text-muted sm:text-base">{base.description}</p>
                <dl className="mt-5 grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
                  {[
                    ["Rows", fmtCount(base.row_count)],
                    ["Owner", base.owner],
                    ["Source", base.source_system],
                    ["Refreshed", `${base.refresh_frequency} · ${relativeTime(base.stats_refreshed_at)}`],
                  ].map(([k, v]) => (
                    <div key={k} className="min-w-0"><dt className="text-xs text-faint">{k}</dt><dd className="mt-0.5 truncate">{v}</dd></div>
                  ))}
                </dl>
              </section>

              <ColumnPicker spec={spec} details={details} base={base} issues={columnIssues}
                onToggle={(ref) => setSpec({ ...spec, select: spec.select.includes(ref) ? spec.select.filter((x) => x !== ref) : [...spec.select, ref] })}
                onSetSelect={(refs) => setSpec({ ...spec, select: refs })}
                onToggleJoin={toggleJoin}
                onMissingColumn={(ds) => setAskingData({ kind: "column", dataset: ds })}
                summary={summaryMode} onSummary={setSummaryMode} />

              {summaryMode && (
                <SummaryEditor spec={spec} details={details} issues={summaryIssues}
                  onChange={(patch) => setSpec({ ...spec, ...patch })} />
              )}

              <FilterEditor spec={spec} details={details} issues={filterIssues}
                onChange={(filters) => setSpec({ ...spec, filters })} />

              <TimeAndSort spec={spec} details={details} timeIssues={timeIssues}
                onTime={(time_range) => setSpec({ ...spec, time_range })}
                onSort={(sort) => setSpec({ ...spec, sort })}
                onRowCap={(row_cap) => setSpec({ ...spec, row_cap })} sortOptions={sortOptions} />

              <ReviewPanel compiled={compiled} compiling={compiling} preview={preview} previewing={previewing}
                issues={issues} details={details} onPreview={runPreview}
                canPreview={!!sendable && (sendable.select.length > 0 || isSummary(sendable)) && issues.length === 0}
                onSubmit={submitRequest} submitting={submitting}
                base={spec.dataset} unmask={spec.unmask ?? []} isOwner={user.role === "approver"}
                onToggleUnmask={(ref) => {
                  const cur = spec.unmask ?? [];
                  setSpec({ ...spec, unmask: cur.includes(ref) ? cur.filter((r) => r !== ref) : [...cur, ref] });
                }} />
            </div>
          ) : (
            <div className="grid h-full place-items-center p-6 text-center text-muted">
              {loadingDatasets ? "Loading…" : "Pick a dataset to start."}
            </div>
          )}
        </main>

        {/* resize handle */}
        {desktop && showChat && layout.chat === "panel" && (
          <div role="separator" aria-orientation="vertical" aria-label="Resize assistant panel" tabIndex={0}
            aria-valuenow={layout.chatWidth} aria-valuemin={CHAT_MIN} aria-valuemax={760}
            data-active={dragging} className="resizer group relative z-10 -mx-1 w-2 shrink-0 outline-none focus-visible:[&>span]:bg-blue"
            onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); setDragging(true); }}
            onPointerMove={onResizeMove}
            onPointerUp={() => { setDragging(false); setLayout({}); }}
            onDoubleClick={() => setLayout({ chatWidth: DEFAULT_LAYOUT.chatWidth })}
            onKeyDown={onResizeKey} title="Drag to resize · double-click to reset">
            <span className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-line transition-colors" />
          </div>
        )}

        {/* assistant */}
        <div className={cx("min-w-0 bg-surface/40", !showChat ? "hidden" : desktop && layout.chat === "panel" ? "shrink-0" : "flex-1")}
          style={desktop && layout.chat === "panel" ? { width: layout.chatWidth } : undefined}>
          <ChatPanel userId={user.user_id} onSpec={applyAssistantSpec} onSubmitted={onSubmitted}
            getSpec={() => (spec && origin !== "default" ? sendableSpec(spec) : null)}
            mode={!desktop ? "mobile" : chatFull ? "full" : "panel"}
            onExpand={() => setLayout({ chat: "full" })}
            onCollapse={() => setLayout({ chat: "panel" })}
            onHide={() => setLayout({ chat: "hidden" })}
            onOpenEditor={() => (desktop ? setLayout({ chat: "panel" }) : setTab("request"))} />
        </div>
      </div>

      {/* desktop: reopen the assistant */}
      {desktop && active && layout.chat === "hidden" && !layout.focus && (
        <button onClick={() => setLayout({ chat: "panel" })}
          className="fixed right-5 bottom-5 z-20 flex items-center gap-2 rounded-full bg-orange px-4 py-2.5 text-sm font-semibold text-on-accent shadow-lg shadow-orange/30 transition hover:bg-orange/90 animate-[pulse-ring_2s_ease-out_3]">
          <Icon name="sparkle" /> Ask the assistant
        </button>
      )}

      {/* mobile tabs */}
      {!desktop && (
        <nav className="grid shrink-0 grid-cols-3 border-t border-line bg-surface pb-[env(safe-area-inset-bottom)]">
          {([["datasets", "Datasets", "database"], ["request", "Request", "table"], ["assistant", "Assistant", "sparkle"]] as [MobileTab, string, string][]).map(([t, label, icon]) => (
            <button key={t} onClick={() => setTab(t)} aria-current={tab === t}
              className={cx("relative flex flex-col items-center gap-1 py-2.5 text-[11px] transition", tab === t ? "text-fg" : "text-muted")}>
              {tab === t && <span className="absolute top-0 h-0.5 w-10 rounded-full bg-orange" />}
              <Icon name={icon} className={cx("size-5", tab === t && "text-blue-light")} />
              {label}
            </button>
          ))}
        </nav>
      )}
    </div>
  );
}
