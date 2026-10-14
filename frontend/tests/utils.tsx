import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";
import { AuthProvider } from "@/lib/auth";
import { ThemeProvider } from "@/lib/theme";
import { TooltipProvider } from "@/components/ui/overlay";

type Handler = (url: URL, init?: RequestInit) => { status?: number; body?: unknown; headers?: Record<string, string> } | undefined;

/** Route-based fetch mock. Unmatched requests return 404 so tests notice unexpected calls. */
export function mockFetch(routes: Record<string, Handler | unknown>) {
  const calls: { url: URL; init?: RequestInit }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    calls.push({ url, init });
    const key = Object.keys(routes).find((k) => {
      const [method, path] = k.includes(" ") ? k.split(" ") : ["ANY", k];
      return (method === "ANY" || method === (init?.method ?? "GET")) && url.pathname === `/api/v1${path}`;
    });
    if (!key) return new Response(JSON.stringify({ error: { code: "not_found", message: `unmocked ${url.pathname}` } }), { status: 404, headers: { "content-type": "application/json" } });
    const r = routes[key];
    const isSpec = !!r && typeof r === "object" && !Array.isArray(r) && ("status" in (r as object) || "headers" in (r as object));
    const res = typeof r === "function" ? (r as Handler)(url, init) ?? {} : isSpec ? (r as any) : { body: r };
    return new Response(res.body === undefined ? null : JSON.stringify(res.body), {
      status: res.status ?? 200,
      headers: { "content-type": "application/json", ...(res.headers ?? {}) },
    });
  });
  vi.stubGlobal("fetch", fn);
  return { fn, calls };
}

export const demoUser = { id: 1, email: "demo@finsight.example", full_name: "Demo", role: "analyst", is_demo: true, email_verified: true, created_at: "2026-01-01T00:00:00Z" };
export const sessionOk = { status: 200, body: { access_token: "tok", token_type: "bearer", expires_at: "2099-01-01T00:00:00Z", user: demoUser } };

export function renderWithProviders(ui: ReactNode, { route = "/", path = "*" }: { route?: string; path?: string } = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ThemeProvider>
        <TooltipProvider>
          <MemoryRouter initialEntries={[route]}>
            <AuthProvider>
              <Routes><Route path={path} element={ui} /><Route path="/login" element={<div>LOGIN PAGE</div>} /></Routes>
            </AuthProvider>
          </MemoryRouter>
        </TooltipProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}
