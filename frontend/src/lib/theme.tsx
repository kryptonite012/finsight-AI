import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

export type Theme = "dark" | "light" | "system";
const Ctx = createContext<{ theme: Theme; resolved: "dark" | "light"; setTheme: (t: Theme) => void } | null>(null);

function resolve(t: Theme): "dark" | "light" {
  if (t === "system") return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  return t;
}

function readStored(): Theme {
  try {
    const v = localStorage.getItem("fs-theme");
    return v === "light" || v === "system" || v === "dark" ? v : "dark";
  } catch {
    return "dark";
  }
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, set] = useState<Theme>(readStored);
  const [resolved, setResolved] = useState<"dark" | "light">(() => resolve(readStored()));

  useEffect(() => {
    const r = resolve(theme);
    setResolved(r);
    document.documentElement.classList.toggle("dark", r === "dark");
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", r === "dark" ? "#0a0f1c" : "#f5f8fb");
    if (theme !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const fn = () => {
      setResolved(mq.matches ? "dark" : "light");
      document.documentElement.classList.toggle("dark", mq.matches);
    };
    mq.addEventListener?.("change", fn);
    return () => mq.removeEventListener?.("change", fn);
  }, [theme]);

  const setTheme = useCallback((t: Theme) => {
    try {
      localStorage.setItem("fs-theme", t); // UI convenience only; the server-side preference is the source of truth
    } catch {
      /* storage unavailable */
    }
    set(t);
  }, []);

  return <Ctx.Provider value={{ theme, resolved, setTheme }}>{children}</Ctx.Provider>;
}

export function useTheme() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useTheme outside ThemeProvider");
  return v;
}
