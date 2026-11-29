import { useCallback, useState } from "react";

export type Theme = "light" | "dark";
const KEY = "dataport.theme";

/** Saved choice, else light (the Linen / Navy / Amber theme). */
export function savedTheme(): Theme {
  try {
    const t = localStorage.getItem(KEY);
    if (t === "light" || t === "dark") return t;
  } catch { /* storage blocked */ }
  return "light";
}

export function applyTheme(t: Theme) {
  document.documentElement.dataset.theme = t;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", t === "light" ? "#f3ede2" : "#0d1424");
  try { localStorage.setItem(KEY, t); } catch { /* ignore */ }
}

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme as Theme) || savedTheme());
  const toggle = useCallback(() => {
    setTheme((t) => {
      const next = t === "light" ? "dark" : "light";
      applyTheme(next);
      return next;
    });
  }, []);
  return [theme, toggle];
}
