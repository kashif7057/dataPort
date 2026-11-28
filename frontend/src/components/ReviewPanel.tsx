import { useState, type ReactNode } from "react";
import type { CompileResult, DatasetDetail, FieldIssue, PreviewResult } from "../api/types";
import { cx } from "../lib/cx";
import { fmtCount, fmtNumber } from "../lib/format";
import { Badge, Button, Icon, SectionTitle, Spinner } from "./ui";

const KEYWORDS = /^(SELECT|FROM|WHERE|AND|OR|LEFT|JOIN|ON|AS|ORDER|BY|LIMIT|ANY|ARRAY|DATE|IS|NOT|NULL|DISTINCT|BETWEEN|ILIKE|ASC|DESC|IN)$/i;
const TOKEN = /('(?:[^']|'')*')|("(?:[^"]|"")*")|(\b[A-Za-z_]+\b)|(\b\d+(?:\.\d+)?\b)/g;

/** Lightweight SQL highlighting, rendered as React nodes (no innerHTML). */
function highlight(sql: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of sql.matchAll(TOKEN)) {
    const i = m.index ?? 0;
    if (i > last) out.push(sql.slice(last, i));
    const [tok, str, ident, word, num] = m;
    const cls = str ? "text-orange" : ident ? "text-white" : word && KEYWORDS.test(word) ? "text-blue-light font-medium"
      : num ? "text-ok" : "text-muted";
    out.push(<span key={i} className={cls}>{tok}</span>);
    last = i + tok.length;
  }
  out.push(sql.slice(last));
  return out;
}

export function SqlView({ sql }: { sql: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="relative">
      <button className="absolute top-2 right-2 rounded-md border border-line bg-surface px-2 py-1 text-xs text-muted hover:text-white"
        onClick={() => { navigator.clipboard.writeText(sql); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
        {copied ? "Copied" : "Copy"}
      </button>
      <pre className="max-h-[320px] overflow-auto rounded-xl border border-line bg-ink p-4 font-mono text-[12.5px] leading-relaxed text-muted">
        {highlight(sql)}
      </pre>
    </div>
  );
}

function PreviewTable({ preview, details }: { preview: PreviewResult; details: Record<string, DatasetDetail> }) {
  const meta = preview.columns.map((c) => details[c.dataset]?.columns.find((x) => x.name === c.column));
  if (preview.rows.length === 0) {
    return <p className="rounded-xl border border-dashed border-line px-4 py-8 text-center text-sm text-muted">No rows match these filters.</p>;
  }
  return (
    <div className="overflow-auto rounded-xl border border-line">
      <table className="w-full text-left text-[13px]">
        <thead className="sticky top-0 bg-raised text-xs text-muted">
          <tr>
            {preview.columns.map((c, i) => (
              <th key={c.header} className={cx("px-3 py-2.5 font-medium whitespace-nowrap", meta[i]?.is_measure && "text-right")}>
                <span className="inline-flex items-center gap-1">{c.masked && <Icon name="lock" className="size-3 text-orange" />}{c.header}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {preview.rows.map((row, r) => (
            <tr key={r} className="border-t border-line/70 hover:bg-raised/50">
              {row.map((v, i) => (
                <td key={i} className={cx("px-3 py-2 whitespace-nowrap",
                  meta[i]?.is_measure && "text-right font-mono tabular-nums",
                  preview.columns[i].masked && "font-mono text-xs text-orange/80",
                  v === null && "text-faint")}>
                  {v === null ? "—" : meta[i]?.is_measure ? fmtNumber(v as string) : String(v)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ReviewPanel({ compiled, compiling, preview, previewing, issues, details, onPreview, canPreview, onSubmit, submitting }: {
  compiled: CompileResult | null;
  compiling: boolean;
  preview: PreviewResult | null;
  previewing: boolean;
  issues: FieldIssue[];
  details: Record<string, DatasetDetail>;
  onPreview: () => void;
  canPreview: boolean;
  onSubmit: () => void;
  submitting: boolean;
}) {
  const [showSql, setShowSql] = useState(true);
  const current = preview ?? compiled;
  const reasons = preview ? preview.approval_reasons : compiled?.approval_reasons ?? [];
  const needsApproval = reasons.length > 0;

  return (
    <section className="card overflow-hidden">
      <div className="glow border-b border-line p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h3 className="text-lg font-semibold">Review your extract</h3>
            <p className="mt-0.5 text-sm text-muted">Check what will be pulled, then preview real rows before requesting the file.</p>
          </div>
          <div className="flex items-center gap-2">
            {compiling && <Spinner className="text-muted" />}
            {current && (needsApproval
              ? <Badge tone="orange" className="px-2 py-1 text-xs"><Icon name="shield" className="size-3.5" />Needs approver</Badge>
              : <Badge tone="ok" className="px-2 py-1 text-xs"><Icon name="check" className="size-3.5" />Self-approve</Badge>)}
          </div>
        </div>

        {issues.length > 0 && (
          <div className="mt-4 rounded-xl border border-bad/30 bg-bad/10 p-3 text-sm text-bad">
            <p className="font-medium">Fix these before previewing:</p>
            <ul className="mt-1 list-disc pl-5 text-xs">{issues.map((i) => <li key={i.field + i.message}>{i.message}</li>)}</ul>
          </div>
        )}

        {current && (
          <ul className="mt-4 space-y-1.5 text-sm">
            {current.summary.map((s) => (
              <li key={s} className="flex items-start gap-2"><span className="mt-2 size-1.5 shrink-0 rounded-full bg-blue-light" />{s}</li>
            ))}
            {current.warnings.map((w) => (
              <li key={w} className="flex items-start gap-2 text-warn"><Icon name="alert" className="mt-0.5 size-3.5" />{w}</li>
            ))}
          </ul>
        )}
        {needsApproval && (
          <div className="mt-4 rounded-xl border border-orange/30 bg-orange/[0.07] p-3 text-sm">
            <p className="font-medium text-orange">An approver will review this request because:</p>
            <ul className="mt-1 list-disc pl-5 text-xs text-white/80">{reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          </div>
        )}
      </div>

      {current && (
        <div className="space-y-5 p-5">
          <div>
            <SectionTitle right={<button className="text-xs text-muted hover:text-white" onClick={() => setShowSql((s) => !s)}>{showSql ? "Hide" : "Show"}</button>}>
              <span className="flex items-center gap-2"><Icon name="code" className="text-blue-light" /> Generated SQL
                <span className="font-normal text-faint">compiled from your request, never written by AI</span></span>
            </SectionTitle>
            {showSql && <SqlView sql={current.sql} />}
          </div>

          <div>
            <SectionTitle right={preview && (
              <span className="text-xs text-muted">
                {preview.row_estimate.timed_out ? "Row count timed out"
                  : `${fmtCount(preview.row_estimate.count)}${preview.row_estimate.exceeds_cap ? "+" : ""} rows match · showing ${preview.rows.length}`}
              </span>)}>
              <span className="flex items-center gap-2"><Icon name="table" className="text-blue-light" /> Preview</span>
            </SectionTitle>
            {preview ? <PreviewTable preview={preview} details={details} /> : (
              <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-line px-4 py-8 text-center">
                <p className="text-sm text-muted">Run a preview to see the first 20 rows and the exact row count.</p>
                <Button variant="primary" onClick={onPreview} disabled={!canPreview || previewing}>
                  {previewing ? <Spinner /> : <Icon name="play" />} Preview rows
                </Button>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-5">
            <p className="text-xs text-faint">
              You'll get an email with a secure download link (valid 24 h) once the extract is ready.
            </p>
            <div className="flex gap-2">
              {preview && <Button onClick={onPreview} disabled={previewing}>{previewing ? <Spinner /> : "Refresh preview"}</Button>}
              <Button variant="accent" disabled={!canPreview || submitting} onClick={onSubmit}>
                {submitting ? <Spinner /> : <Icon name="send" />} {needsApproval ? "Send for approval" : "Request extract"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
