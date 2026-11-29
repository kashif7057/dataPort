import type { ButtonHTMLAttributes, ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTheme } from "../lib/theme";
import { cx } from "../lib/cx";

type Variant = "primary" | "accent" | "ghost" | "outline";

export function Button({ variant = "outline", className, children, ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  const styles: Record<Variant, string> = {
    // orange = the one primary action per screen (10% accent)
    accent: "bg-orange text-on-accent font-semibold hover:bg-orange/90 shadow-[0_0_24px_-6px] shadow-orange/60",
    primary: "bg-blue text-on-primary font-medium hover:bg-blue-light",
    outline: "border border-line-strong text-fg hover:bg-raised",
    ghost: "text-muted hover:text-fg hover:bg-raised",
  };
  return (
    <button
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 text-sm transition",
        "disabled:cursor-not-allowed disabled:opacity-40",
        styles[variant], className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
}

type Tone = "neutral" | "blue" | "orange" | "ok" | "warn" | "bad";

export function Badge({ tone = "neutral", children, className, title }:
  { tone?: Tone; children: ReactNode; className?: string; title?: string }) {
  const tones: Record<Tone, string> = {
    neutral: "bg-raised text-muted border-line",
    blue: "bg-blue/12 text-blue-light border-blue/30",
    orange: "bg-orange/12 text-orange-ink border-orange/30",
    ok: "bg-ok/12 text-ok border-ok/30",
    warn: "bg-warn/12 text-warn border-warn/30",
    bad: "bg-bad/12 text-bad border-bad/30",
  };
  return (
    <span title={title} className={cx("inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium leading-none", tones[tone], className)}>
      {children}
    </span>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <span className={cx("inline-block size-4 animate-spin rounded-full border-2 border-current border-r-transparent", className)} />;
}

export function SectionTitle({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-3 flex items-center justify-between">
      <h3 className="text-[13px] font-semibold tracking-wide text-fg/90">{children}</h3>
      {right}
    </div>
  );
}

export function Logo({ className, onClick }: { className?: string; onClick?: () => void }) {
  const Tag = onClick ? "button" : "div";
  return (
    <Tag onClick={onClick} title={onClick ? "Home" : undefined} className={cx("flex items-center gap-2", onClick && "cursor-pointer rounded-lg transition hover:opacity-85", className)}>
      <svg viewBox="0 0 32 32" className="size-7">
        <rect width="32" height="32" rx="8" fill="var(--color-raised)" />
        <path d="M9 8h7a8 8 0 0 1 0 16H9z" fill="none" stroke="var(--color-blue)" strokeWidth="3" />
        <circle cx="23" cy="9" r="3" fill="var(--color-orange)" />
      </svg>
      <span className="text-[17px] font-semibold tracking-tight">DataPort</span>
    </Tag>
  );
}

// Minimal inline icon set (no icon dependency)
const paths: Record<string, string> = {
  search: "M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16Zm10 2-4.35-4.35",
  x: "M18 6 6 18M6 6l12 12",
  plus: "M12 5v14M5 12h14",
  check: "M20 6 9 17l-5-5",
  lock: "M7 11V7a5 5 0 0 1 10 0v4M5 11h14v10H5z",
  table: "M3 5h18v14H3zM3 10h18M9 10v9",
  calendar: "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4",
  filter: "M3 5h18l-7 8v6l-4 2v-8z",
  code: "m16 18 6-6-6-6M8 6l-6 6 6 6",
  play: "M7 4v16l13-8z",
  shield: "M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z",
  sparkle: "M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6",
  send: "M22 2 11 13M22 2l-7 20-4-9-9-4z",
  link: "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1",
  logout: "M9 21H5V3h4M16 17l5-5-5-5M21 12H9",
  copy: "M8 8h12v12H8zM4 16V4h12",
  alert: "M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  sort: "M7 4v16M3 16l4 4 4-4M17 20V4M13 8l4-4 4 4",
  download: "M12 3v12M7 10l5 5 5-5M5 21h14",
  maximize: "M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7",
  minimize: "M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7",
  sidebar: "M3 4h18v16H3zM9 4v16",
  chat: "M21 12a8 8 0 0 1-11.6 7.1L3 21l1.9-6.4A8 8 0 1 1 21 12z",
  database: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  edit: "M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8",
  inbox: "M22 12h-6l-2 3h-4l-2-3H2M5.5 5h13L22 12v7H2v-7z",
  chart: "M3 3v18h18M7 15l4-4 3 3 5-6",
  refresh: "M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5",
  history: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2",
  focus: "M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4",
  menu: "M4 6h16M4 12h16M4 18h16",
  chevron: "m9 6 6 6-6 6",
  layers: "m12 2 10 5-10 5L2 7zM2 12l10 5 10-5M2 17l10 5 10-5",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  moon: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
};

export function Icon({ name, className }: { name: keyof typeof paths | string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round"
         strokeLinejoin="round" className={cx("size-4 shrink-0", className)} aria-hidden>
      <path d={paths[name] ?? ""} />
    </svg>
  );
}

/** Simple modal dialog: Escape and backdrop click close it. */
export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  // portalled to <body> so no ancestor (transforms, overflow) can clip or offset the overlay
  return createPortal(
    <div className="fixed inset-0 z-50 grid place-items-end bg-black/60 backdrop-blur-sm sm:place-items-center sm:p-6" role="dialog" aria-modal
         onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
         onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <div className={cx("card max-h-[92vh] w-full overflow-y-auto rounded-b-none p-6 shadow-2xl shadow-black/50 sm:rounded-2xl animate-[rise_.25s_ease-out]", wide ? "sm:max-w-3xl" : "sm:max-w-lg")}>
        <div className="mb-4 flex items-start justify-between gap-4">
          <h2 className="text-lg font-semibold">{title}</h2>
          <button onClick={onClose} className="rounded-lg p-1 text-muted hover:bg-raised hover:text-fg" aria-label="Close"><Icon name="x" /></button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  );
}

export function IconButton({ icon, title, onClick, active, className }:
  { icon: string; title: string; onClick: () => void; active?: boolean; className?: string }) {
  return (
    <button onClick={onClick} title={title} aria-label={title} aria-pressed={active}
      className={cx("grid size-8 place-items-center rounded-lg transition", active ? "bg-blue/15 text-blue-light" : "text-muted hover:bg-raised hover:text-fg", className)}>
      <Icon name={icon} />
    </button>
  );
}

/** Light (Linen / Navy / Amber) ⇄ dark (Harbour) switch. */
export function ThemeToggle({ className }: { className?: string }) {
  const [theme, toggle] = useTheme();
  return <IconButton icon={theme === "light" ? "moon" : "sun"} title={theme === "light" ? "Dark mode" : "Light mode"} onClick={toggle} className={className} />;
}
