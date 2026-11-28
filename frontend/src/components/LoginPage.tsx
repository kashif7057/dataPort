import { useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { Badge, Button, Icon, Logo, Spinner } from "./ui";

const DEMO_USERS = [
  { email: "analyst@dataport.local", label: "Analyst", hint: "Finance" },
  { email: "analyst.south@dataport.local", label: "South analyst", hint: "Row-level policy" },
  { email: "approver@dataport.local", label: "Approver", hint: "Finance + Payroll" },
  { email: "admin@dataport.local", label: "Admin", hint: "Everything" },
];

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
    <div className="glow relative min-h-full overflow-hidden">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-6">
        <Logo />
        <Badge tone="blue">MTech project · NIT Calicut</Badge>
      </header>

      <main className="mx-auto grid max-w-6xl items-center gap-12 px-6 pb-16 pt-6 lg:grid-cols-[1.15fr_1fr] lg:pt-16">
        <section>
          <Badge tone="orange" className="mb-6">
            <Icon name="sparkle" className="size-3" /> Self-service data extracts
          </Badge>
          <h1 className="text-5xl leading-[1.05] font-semibold tracking-tight sm:text-6xl">
            Data that <span className="font-serif font-normal italic text-blue-light">answers</span> you.
          </h1>
          <p className="mt-6 max-w-xl text-lg text-muted">
            Ask for invoices, payments or ledger extracts in plain English. Review the columns, filters and the exact
            SQL, then get the file by email. No ticket to the data team.
          </p>
          <ul className="mt-8 grid max-w-xl gap-3 text-sm text-white/80 sm:grid-cols-2">
            {[
              ["shield", "The AI never writes SQL. A deterministic compiler does."],
              ["lock", "Personal data masked unless you're entitled to it."],
              ["filter", "Row-level access built into every query."],
              ["check", "Every extract is audited and hash-chained."],
            ].map(([icon, text]) => (
              <li key={text} className="flex items-start gap-2.5">
                <span className="mt-0.5 rounded-md bg-blue/15 p-1 text-blue-light"><Icon name={icon} className="size-3.5" /></span>
                {text}
              </li>
            ))}
          </ul>
        </section>

        <section className="card p-7 shadow-2xl shadow-black/40">
          <h2 className="text-xl font-semibold">Sign in</h2>
          <p className="mt-1 text-sm text-muted">Use a demo account. The password is your DEMO_USER_PASSWORD.</p>

          <div className="mt-5 grid grid-cols-2 gap-2">
            {DEMO_USERS.map((u) => (
              <button
                key={u.email}
                type="button"
                onClick={() => setEmail(u.email)}
                className={`rounded-lg border px-3 py-2 text-left transition ${
                  email === u.email ? "border-blue bg-blue/10" : "border-line hover:border-line-strong hover:bg-raised"
                }`}
              >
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
                     onChange={(e) => setPassword(e.target.value)} required autoFocus />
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
        </section>
      </main>
    </div>
  );
}
