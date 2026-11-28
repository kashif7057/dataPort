import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cx } from "../lib/cx";

type Variant = "primary" | "accent" | "ghost" | "outline";

export function Button({ variant = "outline", className, children, ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  const styles: Record<Variant, string> = {
    // orange = the one primary action per screen (10% accent)
    accent: "bg-orange text-ink font-semibold hover:bg-orange/90 shadow-[0_0_24px_-6px] shadow-orange/60",
    primary: "bg-blue text-white font-medium hover:bg-blue-light",
    outline: "border border-line-strong text-white hover:bg-raised",
    ghost: "text-muted hover:text-white hover:bg-raised",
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
    orange: "bg-orange/12 text-orange border-orange/30",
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
      <h3 className="text-[13px] font-semibold tracking-wide text-white/90">{children}</h3>
      {right}
    </div>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <div className={cx("flex items-center gap-2", className)}>
      <svg viewBox="0 0 32 32" className="size-7">
        <rect width="32" height="32" rx="8" fill="#141a26" />
        <path d="M9 8h7a8 8 0 0 1 0 16H9z" fill="none" stroke="#3B6CF5" strokeWidth="3" />
        <circle cx="23" cy="9" r="3" fill="#FF7A1A" />
      </svg>
      <span className="text-[17px] font-semibold tracking-tight">DataPort</span>
    </div>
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
};

export function Icon({ name, className }: { name: keyof typeof paths | string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round"
         strokeLinejoin="round" className={cx("size-4 shrink-0", className)} aria-hidden>
      <path d={paths[name] ?? ""} />
    </svg>
  );
}
