import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { Role, User } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { cx } from "../lib/cx";
import { CatalogEditor } from "./admin/CatalogEditor";
import { DataRequestsAdmin, UsersPage } from "./admin/AdminPages";
import { ApprovalsPage } from "./ApprovalsPage";
import { BuildView } from "./BuildView";
import { InsightsPage } from "./InsightsPage";
import { RequestsPage } from "./RequestsPage";
import { Badge, Button, Icon, Logo, ThemeToggle } from "./ui";

type View = "build" | "requests" | "approvals" | "insights" | "catalog" | "data-requests" | "users";

/** Admins run the data platform (catalog, new-data requests, access, metrics); they never build or approve extracts. */
const NAV: Record<Role, [View, string, string][]> = {
  analyst: [["build", "Build request", "table"], ["requests", "My requests", "inbox"]],
  approver: [["build", "Build request", "table"], ["requests", "My requests", "inbox"], ["approvals", "Approvals", "check"]],
  admin: [["insights", "Insights", "chart"], ["catalog", "Catalog", "database"], ["data-requests", "Data requests", "layers"], ["users", "Users", "users"]],
};
const HOME: Record<Role, View> = { analyst: "build", approver: "build", admin: "insights" };

function initialView(role: Role): { view: View; highlight: string | null } {
  const q = new URLSearchParams(window.location.search);
  const allowed = NAV[role].map(([v]) => v);
  if (q.get("request") && allowed.includes("requests")) return { view: "requests", highlight: q.get("request") };
  const v = q.get("view") as View | null;
  return { view: v && allowed.includes(v) ? v : HOME[role], highlight: null };
}

export function Workspace({ user }: { user: User }) {
  const { logout } = useAuth();
  const [{ view, highlight }, setNav] = useState(() => initialView(user.role));
  const [menu, setMenu] = useState(false);
  const home = HOME[user.role];
  const go = (v: View, h: string | null = null) => {
    setNav({ view: v, highlight: h });
    setMenu(false);
    window.history.replaceState(null, "", v === home ? "/" : v === "requests" && h ? `/?request=${h}` : `/?view=${v}`);
  };

  // badges: approvals waiting (approver), open data requests (admin)
  const [badges, setBadges] = useState<Partial<Record<View, number>>>({});
  const refreshBadges = useCallback(() => {
    if (user.role === "approver") api.approvals().then((xs) => setBadges({ approvals: xs.length })).catch(() => {});
    if (user.role === "admin")
      api.allDataRequests().then((xs) => setBadges({ "data-requests": xs.filter((r) => r.status === "open").length })).catch(() => {});
  }, [user.role]);
  useEffect(() => {
    refreshBadges();
    const t = setInterval(refreshBadges, 30000);
    return () => clearInterval(t);
  }, [refreshBadges]);

  const nav = NAV[user.role];
  const isData = user.role !== "admin";
  const navButton = ([v, label, icon]: [View, string, string], mobile = false) => (
    <button key={v} onClick={() => go(v)} aria-current={view === v ? "page" : undefined}
      className={cx("inline-flex items-center gap-2 rounded-lg text-sm transition",
        mobile ? "w-full px-3 py-2.5" : "px-3 py-1.5",
        view === v ? "bg-raised text-fg" : "text-muted hover:text-fg")}>
      {mobile && <Icon name={icon} />}
      {label}
      {!!badges[v] && (
        <span className="grid min-w-5 place-items-center rounded-full bg-orange px-1.5 text-[11px] font-semibold text-on-accent">{badges[v]}</span>
      )}
    </button>
  );

  return (
    <div className="flex h-full flex-col">
      <header className="relative flex items-center gap-3 border-b border-line px-3 py-2.5 sm:gap-6 sm:px-5 sm:py-3">
        <Logo onClick={() => go(home)} />
        <nav className="hidden gap-1 rounded-xl border border-line p-1 md:flex">{nav.map((n) => navButton(n))}</nav>
        <span className="truncate text-sm text-muted md:hidden">{nav.find(([v]) => v === view)?.[1]}</span>
        <div className="ml-auto flex items-center gap-2 sm:gap-3">
          <div className="hidden text-right leading-tight lg:block">
            <div className="text-sm font-medium">{user.full_name}</div>
            <div className="text-[11px] text-muted">{user.email}</div>
          </div>
          <Badge tone={user.role === "admin" ? "orange" : "blue"} className="hidden sm:inline-flex">{user.role}</Badge>
          <ThemeToggle />
          <span className="hidden md:block"><Button variant="ghost" className="px-2" onClick={logout} title="Sign out"><Icon name="logout" /></Button></span>
          <button className="relative rounded-lg p-2 text-muted hover:bg-raised hover:text-fg md:hidden" onClick={() => setMenu(!menu)} aria-label="Menu" aria-expanded={menu}>
            <Icon name={menu ? "x" : "menu"} />
            {!menu && Object.values(badges).some(Boolean) && <span className="absolute top-1.5 right-1.5 size-2 rounded-full bg-orange" />}
          </button>
        </div>
        {menu && (
          <div className="rise absolute inset-x-0 top-full z-40 space-y-1 border-b border-line bg-surface p-3 shadow-2xl shadow-black/50 md:hidden">
            {nav.map((n) => navButton(n, true))}
            <div className="mt-2 flex items-center gap-3 border-t border-line px-3 pt-3">
              <div className="min-w-0 flex-1 leading-tight">
                <div className="truncate text-sm font-medium">{user.full_name}</div>
                <div className="truncate text-[11px] text-muted">{user.email} · {user.role}</div>
              </div>
              <Button variant="ghost" onClick={logout}><Icon name="logout" />Sign out</Button>
            </div>
          </div>
        )}
      </header>

      {view === "requests" && <main className="min-h-0 flex-1 overflow-y-auto"><RequestsPage highlight={highlight} user={user} /></main>}
      {view === "approvals" && <main className="min-h-0 flex-1 overflow-y-auto"><ApprovalsPage onChanged={refreshBadges} /></main>}
      {view === "insights" && <main className="min-h-0 flex-1 overflow-y-auto"><InsightsPage /></main>}
      {view === "catalog" && <main className="min-h-0 flex-1 overflow-y-auto"><CatalogEditor /></main>}
      {view === "data-requests" && <main className="min-h-0 flex-1 overflow-y-auto"><DataRequestsAdmin onChanged={refreshBadges} /></main>}
      {view === "users" && <main className="min-h-0 flex-1 overflow-y-auto"><UsersPage /></main>}

      {/* kept mounted so the request and the chat survive switching tabs */}
      {isData && (
        <div className={cx("min-h-0 flex-1", view === "build" ? "flex flex-col" : "hidden")}>
          <BuildView user={user} active={view === "build"} onSubmitted={(id) => go("requests", id)} />
        </div>
      )}
    </div>
  );
}
