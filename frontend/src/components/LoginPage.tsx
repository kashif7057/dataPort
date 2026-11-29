import { useEffect, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { cx } from "../lib/cx";
import { Badge, Button, Icon, Logo, Spinner, ThemeToggle } from "./ui";

const DEMO_USERS = [
  { email: "analyst@dataport.local", label: "Analyst", hint: "Finance" },
  { email: "analyst.south@dataport.local", label: "South analyst", hint: "Row-level policy" },
  { email: "approver@dataport.local", label: "Approver", hint: "Finance + Payroll" },
  { email: "admin@dataport.local", label: "Admin", hint: "Catalog & data requests" },
];

/** Scenes for the animated "ask → spec → SQL → inbox" demo. Illustrative, mirrors what the real app produces. */
const SCENES = [
  {
    ask: "Overdue invoices above 5 lakh this financial year, with vendor names",
    dataset: "Vendor Invoices",
    chips: ["status = overdue", "total ≥ ₹5,00,000", "FY 2026-27", "+ Vendors"],
    sql: ["SELECT i.invoice_number, v.vendor_name, i.total_amount", "FROM warehouse.invoices i",
      "LEFT JOIN warehouse.vendors v ON v.vendor_id = i.vendor_id", "WHERE i.status = $1 AND i.total_amount >= $2",
      "  AND i.invoice_date BETWEEN $3 AND $4", "ORDER BY i.invoice_id LIMIT 100000"],
    result: "1,284 rows · self-approved",
  },
  {
    ask: "All NEFT payments to MSME vendors last quarter",
    dataset: "Vendor Payments",
    chips: ["mode = NEFT", "vendor is MSME", "Jul – Sep 2026", "+ Vendors"],
    sql: ["SELECT p.utr_reference, p.payment_date, p.net_amount, v.vendor_name", "FROM warehouse.payments p",
      "LEFT JOIN warehouse.vendors v ON v.vendor_id = p.vendor_id", "WHERE p.payment_mode = $1 AND v.msme_registered = $2",
      "  AND p.payment_date BETWEEN $3 AND $4", "ORDER BY p.payment_id LIMIT 100000"],
    result: "3,912 rows · delivered by email",
  },
  {
    ask: "Last month's payroll for the South region",
    dataset: "Payroll Register",
    chips: ["Oct 2026", "region = South", "names masked", "restricted"],
    sql: ["SELECT p.pay_month, 'pii_' || substr(hmac(e.full_name), 1, 16),", "       p.gross_pay, p.net_pay",
      "FROM warehouse.payroll p", "LEFT JOIN warehouse.employees e ON e.employee_id = p.employee_id",
      "LEFT JOIN warehouse.cost_centres c ON c.cost_centre_id = e.cost_centre_id",
      "WHERE p.pay_month = $1 AND c.region = $2 ORDER BY p.payroll_id"],
    result: "Sent to an approver · restricted data",
  },
];

const TICKER = [
  "Unpaid invoices from Kerala suppliers", "GL entries for cost centre CC-104 in Q2", "TDS deducted per vendor this FY",
  "Disputed invoices older than 60 days", "RTGS payments above 1 crore", "Expense lines booked to Marketing last month",
  "Vendors without a GSTIN", "Partially paid invoices, biggest first",
];

function useReducedMotion() {
  const [r] = useState(() => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);
  return r;
}

/** Drives the demo: types the question, then reveals chips, SQL lines and the result, then moves to the next scene. */
function LiveDemo() {
  const reduced = useReducedMotion();
  const [scene, setScene] = useState(0);
  const [t, setT] = useState(0); // elapsed ticks of 40 ms within the scene
  const s = SCENES[scene];
  const typed = reduced ? s.ask.length : Math.min(s.ask.length, Math.floor(t / 1.2));
  const after = reduced ? 999 : t - s.ask.length * 1.2; // ticks since typing finished
  const chips = after < 8 ? 0 : Math.min(s.chips.length, Math.floor((after - 8) / 6) + 1);
  const sqlLines = after < 36 ? 0 : Math.min(s.sql.length, Math.floor((after - 36) / 5) + 1);
  const done = after > 36 + s.sql.length * 5 + 8;

  useEffect(() => {
    const id = setInterval(() => {
      setT((x) => {
        if (reduced ? x > 150 : x > s.ask.length * 1.2 + 36 + s.sql.length * 5 + 90) {
          setScene((n) => (n + 1) % SCENES.length);
          return 0;
        }
        return x + 1;
      });
    }, 40);
    return () => clearInterval(id);
  }, [reduced, s]);

  return (
    <div className="card relative overflow-hidden p-0 shadow-2xl shadow-blue/10" aria-label="Animated example of DataPort turning a question into SQL">
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
        <span className="size-2.5 rounded-full bg-bad/70" /><span className="size-2.5 rounded-full bg-warn/70" /><span className="size-2.5 rounded-full bg-ok/70" />
        <span className="ml-2 text-[11px] text-faint">dataport · assistant</span>
        <div className="ml-auto flex gap-1">
          {SCENES.map((_, i) => (
            <button key={i} onClick={() => { setScene(i); setT(0); }} aria-label={`Example ${i + 1}`}
              className={cx("h-1.5 rounded-full transition-all", i === scene ? "w-5 bg-orange" : "w-1.5 bg-line-strong hover:bg-muted")} />
          ))}
        </div>
      </div>
      <div className="space-y-3 p-4 text-sm">
        <div className="flex min-h-[66px] items-start justify-end">
          <div className="max-w-[88%] rounded-2xl rounded-br-md bg-blue px-3.5 py-2.5 text-on-primary">
            <span className={cx(typed < s.ask.length && "caret")}>{s.ask.slice(0, typed)}</span>
          </div>
        </div>
        <div className={cx("rounded-2xl rounded-bl-md border border-line bg-raised/60 px-3.5 py-3 transition-opacity duration-500", chips ? "opacity-100" : "opacity-0")}>
          <div className="mb-2 flex items-center gap-2 text-xs text-muted">
            <Icon name="table" className="size-3.5 text-blue-light" /> {s.dataset}
          </div>
          <div className="flex min-h-6 flex-wrap gap-1.5">
            {s.chips.slice(0, chips).map((c) => (
              <span key={c} className="rise rounded-md border border-blue/30 bg-blue/10 px-2 py-0.5 text-[11px] text-blue-light">{c}</span>
            ))}
          </div>
        </div>
        <pre className="h-[150px] overflow-hidden rounded-xl border border-line bg-ink/80 p-3 font-mono text-[11px] leading-[1.65] text-fg/80">
          {s.sql.slice(0, sqlLines).map((l, i) => (
            <div key={scene + "-" + i} className="rise whitespace-pre">
              {l.split(/(\bSELECT\b|\bFROM\b|\bLEFT JOIN\b|\bWHERE\b|\bAND\b|\bORDER BY\b|\bLIMIT\b|\bBETWEEN\b|\bON\b|\$\d)/).map((tok, j) =>
                /^(SELECT|FROM|LEFT JOIN|WHERE|AND|ORDER BY|LIMIT|BETWEEN|ON)$/.test(tok) ? <span key={j} className="text-blue-light">{tok}</span>
                  : /^\$\d$/.test(tok) ? <span key={j} className="text-orange-ink">{tok}</span> : tok)}
            </div>
          ))}
        </pre>
        <div className={cx("flex items-center gap-2 rounded-xl border px-3 py-2 text-xs transition-all duration-500",
          done ? "border-ok/30 bg-ok/10 text-ok opacity-100" : "border-transparent opacity-0")}>
          <Icon name="inbox" className="size-3.5" /> {s.result}
        </div>
      </div>
    </div>
  );
}

export function LoginPage() {
  const { login } = useAuth();
  const [email, setEmail] = useState("analyst@dataport.local");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not reach the server");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="relative min-h-full overflow-x-hidden">
      {/* moving background */}
      <div className="pointer-events-none absolute inset-0 -z-0 overflow-hidden" aria-hidden>
        <div className="grid-bg absolute inset-0" />
        <div className="blob left-[-10%] top-[-15%] h-[520px] w-[520px] blob-1 animate-[float-a_18s_ease-in-out_infinite]" />
        <div className="blob right-[-8%] top-[10%] h-[380px] w-[380px] blob-2 animate-[float-b_22s_ease-in-out_infinite]" />
        <div className="blob bottom-[-20%] left-[30%] h-[420px] w-[420px] blob-3 animate-[float-b_26s_ease-in-out_infinite]" />
      </div>

      <div className="relative">
        <header className="mx-auto flex max-w-6xl items-center justify-between px-5 py-5 sm:px-6">
          <Logo />
          <div className="flex items-center gap-3">
            <a href="#signin" className="text-sm text-muted transition hover:text-fg lg:hidden">Sign in ↓</a>
            <ThemeToggle />
          </div>
        </header>

        <main className="mx-auto grid max-w-6xl gap-10 px-5 pb-10 pt-4 sm:px-6 lg:grid-cols-[1.2fr_1fr] lg:gap-14 lg:pt-10">
          <section className="min-w-0">
            <Badge tone="orange" className="rise mb-5">
              <Icon name="sparkle" className="size-3" /> Self-service data extracts
            </Badge>
            <h1 className="rise text-[42px] leading-[1.04] font-semibold tracking-tight sm:text-6xl" style={{ animationDelay: "60ms" }}>
              Data that <span className="shimmer-text font-serif font-normal italic">answers</span> you.
            </h1>
            <p className="rise mt-5 max-w-xl text-base text-muted sm:text-lg" style={{ animationDelay: "120ms" }}>
              Ask for invoices, payments or ledger extracts in plain English. Review the columns, filters and the exact
              SQL, then get the file by email. No ticket to the data team.
            </p>
            <div className="rise mt-8" style={{ animationDelay: "180ms" }}>
              <LiveDemo />
            </div>
          </section>

          <section id="signin" className="lg:sticky lg:top-8 lg:self-start">
            <div className="card rise p-6 shadow-2xl shadow-black/40 backdrop-blur sm:p-7" style={{ animationDelay: "120ms" }}>
              <h2 className="text-xl font-semibold">Sign in</h2>
              <p className="mt-1 text-sm text-muted">Use a demo account. The password is your DEMO_USER_PASSWORD.</p>

              <div className="mt-5 grid grid-cols-2 gap-2">
                {DEMO_USERS.map((u) => (
                  <button key={u.email} type="button" onClick={() => setEmail(u.email)}
                    className={cx("rounded-lg border px-3 py-2 text-left transition",
                      email === u.email ? "border-blue bg-blue/10" : "border-line hover:border-line-strong hover:bg-raised")}>
                    <div className="text-sm font-medium">{u.label}</div>
                    <div className="text-xs text-muted">{u.hint}</div>
                  </button>
                ))}
              </div>

              <form onSubmit={submit} className="mt-5 space-y-4">
                <div>
                  <label className="label" htmlFor="email">Email</label>
                  <input id="email" className="field" type="email" autoComplete="username" value={email}
                         onChange={(e) => setEmail(e.target.value)} required />
                </div>
                <div>
                  <label className="label" htmlFor="password">Password</label>
                  <input id="password" className="field" type="password" autoComplete="current-password" value={password}
                         onChange={(e) => setPassword(e.target.value)} required />
                </div>
                {error && (
                  <p className="flex items-center gap-2 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">
                    <Icon name="alert" /> {error}
                  </p>
                )}
                <Button variant="accent" className="w-full py-2.5" disabled={busy}>
                  {busy ? <Spinner /> : "Sign in"}
                </Button>
              </form>
            </div>

            <ul className="mt-6 grid gap-3 text-sm text-fg/80 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">
              {[
                ["shield", "The AI never writes SQL. A deterministic compiler does."],
                ["lock", "Personal data masked unless you're entitled to it."],
                ["filter", "Row-level access built into every query."],
                ["check", "Every extract is audited and hash-chained."],
              ].map(([icon, text], i) => (
                <li key={text} className="rise flex items-start gap-2.5" style={{ animationDelay: `${240 + i * 70}ms` }}>
                  <span className="mt-0.5 rounded-md bg-blue/15 p-1 text-blue-light"><Icon name={icon} className="size-3.5" /></span>
                  {text}
                </li>
              ))}
            </ul>
          </section>
        </main>

        {/* example questions, scrolling */}
        <div className="relative overflow-hidden border-y border-line bg-surface/40 py-3 [mask-image:linear-gradient(90deg,transparent,black_12%,black_88%,transparent)]" aria-hidden>
          <div className="flex w-max gap-3 animate-[marquee_40s_linear_infinite]">
            {[...TICKER, ...TICKER].map((q, i) => (
              <span key={i} className="whitespace-nowrap rounded-full border border-line px-3 py-1 text-xs text-muted">
                <span className="mr-1.5 text-orange-ink">›</span>{q}
              </span>
            ))}
          </div>
        </div>

        <section className="mx-auto grid max-w-6xl gap-4 px-5 py-10 sm:grid-cols-2 sm:px-6 lg:grid-cols-4">
          {[
            ["chat", "Ask", "Describe the data in your own words: lakh, crore, “last quarter”, typos and all."],
            ["code", "Review", "See the columns, filters, sample rows and the exact SQL before anything runs."],
            ["shield", "Approve", "Small requests run at once. Large or sensitive ones go to an approver."],
            ["inbox", "Receive", "A CSV arrives by email: a login-protected link that expires in 24 hours."],
          ].map(([icon, title, body], i) => (
            <div key={title} className="card group relative overflow-hidden p-5 transition hover:border-blue/40">
              <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-blue to-transparent opacity-0 transition group-hover:opacity-100" />
              <div className="flex items-center gap-2">
                <span className="grid size-8 place-items-center rounded-lg bg-blue/12 text-blue-light"><Icon name={icon} /></span>
                <span className="text-xs text-faint">0{i + 1}</span>
              </div>
              <h3 className="mt-3 font-semibold">{title}</h3>
              <p className="mt-1 text-sm text-muted">{body}</p>
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}
