import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router-dom";
import { DataTable } from "@/components/ui/data-table";
import { ErrorState } from "@/components/ui/feedback";
import { ConfirmDialog, TooltipProvider } from "@/components/ui/overlay";
import { ApiError } from "@/lib/api";
import { LineSeriesChart, MonthlyHeatmap } from "@/components/charts";
import { ThemeProvider } from "@/lib/theme";
import { useAuth } from "@/lib/auth";
import { LoginPage, RegisterPage } from "@/features/auth/AuthPages";
import NewsIntelligence from "@/features/news/NewsIntelligence";
import PortfolioSimulator from "@/features/portfolio/PortfolioSimulator";
import BacktestingLab from "@/features/backtesting/BacktestingLab";
import { mockFetch, renderWithProviders, sessionOk } from "./utils";

afterEach(() => vi.unstubAllGlobals());

class RO { observe() {} unobserve() {} disconnect() {} }
(globalThis as any).ResizeObserver = RO;

describe("DataTable", () => {
  const rows = [{ id: 1, name: "b", v: 2 }, { id: 2, name: "a", v: 1 }];
  const cols = [
    { key: "n", header: "Name", cell: (r: any) => r.name, sortValue: (r: any) => r.name },
    { key: "v", header: "Value", cell: (r: any) => r.v },
  ];
  it("sorts client-side and shows empty state", async () => {
    const { rerender } = render(<TooltipProvider><DataTable columns={cols} rows={rows} rowKey={(r) => r.id} /></TooltipProvider>);
    await userEvent.click(screen.getByRole("button", { name: /sort by name/i }));
    const cells = screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0].textContent);
    expect(cells).toEqual(["a", "b"]);
    rerender(<TooltipProvider><DataTable columns={cols} rows={[]} rowKey={(r: any) => r.id} /></TooltipProvider>);
    expect(screen.getByText("No records")).toBeInTheDocument();
  });
  it("shows loading skeleton when loading without data", () => {
    render(<DataTable columns={cols} rows={undefined} loading rowKey={(r: any) => r.id} />);
    expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument();
  });
});

describe("states & dialogs", () => {
  it("ErrorState shows message, request id and retry", async () => {
    const retry = vi.fn();
    render(<ErrorState error={new ApiError(500, "internal_error", "Boom", null, "req-123")} onRetry={retry} />);
    expect(screen.getByText("Boom")).toBeInTheDocument();
    expect(screen.getByText(/req-123/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(retry).toHaveBeenCalled();
  });
  it("typed confirmation keeps the destructive button disabled until the word matches", async () => {
    const onConfirm = vi.fn();
    render(<ConfirmDialog open onOpenChange={() => undefined} title="Reset?" description="x" typed="RESET" onConfirm={onConfirm} destructive confirmLabel="Reset portfolio" />);
    const btn = screen.getByRole("button", { name: "Reset portfolio" });
    expect(btn).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Confirmation text"), "RESET");
    expect(btn).toBeEnabled();
    await userEvent.click(btn);
    expect(onConfirm).toHaveBeenCalled();
  });
});

describe("charts", () => {
  it("renders a heatmap with one cell per month and accessible titles", () => {
    render(<ThemeProvider><MonthlyHeatmap returns={{ "2024-01": 0.02, "2024-02": -0.01 }} /></ThemeProvider>);
    expect(screen.getByTitle("2024-01: 2.00%")).toBeInTheDocument();
    expect(screen.getByTitle("2024-02: -1.00%")).toBeInTheDocument();
  });
  it("line chart renders without crashing for multiple series", () => {
    const { container } = render(<ThemeProvider><div style={{ width: 600 }}><LineSeriesChart data={[{ date: "2024-01-01", a: 1, b: 2 }]} series={[{ key: "a", label: "A" }, { key: "b", label: "B" }]} /></div></ThemeProvider>);
    expect(container.querySelector(".recharts-responsive-container")).toBeTruthy();
  });
});

describe("auth & routing", () => {
  function Guard() {
    const { status } = useAuth();
    return <div>{status}</div>;
  }
  it("is anonymous when refresh fails (protected routes redirect)", async () => {
    mockFetch({ "POST /auth/refresh": { status: 401, body: { error: { code: "unauthorized", message: "no" } } } });
    renderWithProviders(<Guard />);
    await waitFor(() => expect(screen.getByText("anonymous")).toBeInTheDocument());
  });
  it("restores the session from the refresh cookie", async () => {
    mockFetch({ "POST /auth/refresh": sessionOk });
    renderWithProviders(<Guard />);
    await waitFor(() => expect(screen.getByText("authenticated")).toBeInTheDocument());
  });
  it("login form validates input before calling the API", async () => {
    const { fn } = mockFetch({ "POST /auth/refresh": { status: 401, body: {} } });
    renderWithProviders(<LoginPage />, { route: "/x" });
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter a valid email")).toBeInTheDocument();
    expect(fn.mock.calls.filter((c) => String(c[0]).includes("/auth/login"))).toHaveLength(0);
  });
  it("register form enforces password rules and terms", async () => {
    mockFetch({ "POST /auth/refresh": { status: 401, body: {} } });
    renderWithProviders(<RegisterPage />, { route: "/x" });
    await userEvent.type(await screen.findByLabelText("Email"), "a@b.example");
    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("At least 10 characters")).toBeInTheDocument();
    expect(screen.getByText(/acknowledge the research-only terms/)).toBeInTheDocument();
  });
});

describe("feature pages", () => {
  it("News filters are sent to the API", async () => {
    const { calls } = mockFetch({
      "POST /auth/refresh": sessionOk,
      "/market/symbols": { items: [], total: 0, page: 1, page_size: 200, pages: 0 },
      "/news/publishers": [],
      "/news": { items: [{ id: 5, title: "Fake order story", summary: "", publisher: "Blog", url: null, published_at: null, first_seen_at: "2024-01-01T00:00:00Z",
        is_demo: true, is_duplicate: false, cluster_size: 1, tickers: ["X"], credibility: { status: "suspect", score: null, predicted: 0.1, evidence_status: "insufficient_evidence", confidence_level: "low", calibrated: false },
        sentiment: { label: "positive", polarity: 0.8, is_fallback: true } }], total: 1, page: 1, page_size: 25, pages: 1 },
    });
    renderWithProviders(<NewsIntelligence />, { route: "/app/news" });
    expect(await screen.findByText("Fake order story")).toBeInTheDocument();
    expect(within(screen.getByText("Fake order story").closest("tr")!).getByText("Suspect")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Credibility status"), { target: { value: "contradicted" } });
    await waitFor(() => expect(calls.some((c) => c.url.pathname === "/api/v1/news" && c.url.searchParams.get("status") === "contradicted")).toBe(true));
  });

  it("Portfolio page shows an empty state with a create action", async () => {
    mockFetch({ "POST /auth/refresh": sessionOk, "/portfolios": [] });
    renderWithProviders(<Routes><Route path="*" element={<PortfolioSimulator />} /></Routes>, { route: "/app/portfolio" });
    expect(await screen.findByText("No paper portfolios yet")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /create portfolio|new portfolio/i }).length).toBeGreaterThan(0);
  });

  it("Backtest configuration submits the selected strategies", async () => {
    const { calls } = mockFetch({
      "POST /auth/refresh": sessionOk,
      "/backtests": { items: [], total: 0, page: 1, page_size: 20, pages: 0 },
      "/rl/configurations": { default: { initial_capital: 1e6, strategies: ["equal_weight"], rebalance_every: 5, train_days: 252, val_days: 63, test_days: 126, embargo_days: 5, max_folds: 3, seeds: [7], timesteps: 1000, gamma_dd: 0.5, risk_free_rate: 0.065,
        gate: { enabled: true, c_low: 0.35, c_high: 0.75, g_min: 0.25, c_no_news: 0.75 }, constraints: { max_position_weight: 0.35, max_exposure: 1, cash_reserve: 0, max_turnover: null },
        costs: { schedule: "in_equity_delivery", slippage_bps: 5 }, aggregation: {}, analyses: { bootstrap: true }, rule_params: {}, record_decisions: true },
        presets: { quick_demo: { label: "Quick", config: { strategies: ["equal_weight", "rule_based"] } } } },
      "/rl/algorithms": { rl_available: true, strategies: [{ key: "equal_weight", label: "EW" }, { key: "rule_based", label: "Rule" }] },
      "/experiments": [], "/portfolios/cost-schedules": [{ name: "in_equity_delivery" }], "/auth/preferences": {},
      "/market/symbols": { items: [], total: 0, page: 1, page_size: 200, pages: 0 },
      "POST /backtests": { status: 202, body: { job_id: 1, status: "queued", resource_id: 9 } },
    });
    renderWithProviders(<BacktestingLab />, { route: "/app/backtests?experiment=" });
    await userEvent.click(await screen.findByRole("button", { name: /new backtest/i }));
    const run = await screen.findByRole("button", { name: /run backtest/i });
    await userEvent.click(run);
    await waitFor(() => {
      const post = calls.find((c) => c.url.pathname === "/api/v1/backtests" && c.init?.method === "POST");
      expect(post).toBeTruthy();
      expect(JSON.parse(String(post!.init!.body)).config.strategies).toEqual(["equal_weight", "rule_based"]);
    });
  });
});
