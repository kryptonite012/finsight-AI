import { Component, lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "@/lib/auth";
import { AppShell } from "@/components/layout/AppShell";
import { LoadingBlock } from "@/components/ui/feedback";
import { Button } from "@/components/ui/button";

const Landing = lazy(() => import("@/features/public/Landing"));
const Login = lazy(() => import("@/features/auth/AuthPages").then((m) => ({ default: m.LoginPage })));
const Register = lazy(() => import("@/features/auth/AuthPages").then((m) => ({ default: m.RegisterPage })));
const Reset = lazy(() => import("@/features/auth/AuthPages").then((m) => ({ default: m.ResetPage })));
const Overview = lazy(() => import("@/features/dashboard/Overview"));
const Market = lazy(() => import("@/features/market/MarketExplorer"));
const Markets = lazy(() => import("@/features/markets/MarketsHome"));
const Stocks = lazy(() => import("@/features/markets/StocksScreener"));
const StockDetail = lazy(() => import("@/features/markets/StockDetail"));
const Watchlist = lazy(() => import("@/features/watchlist/WatchlistPage"));
const News = lazy(() => import("@/features/news/NewsIntelligence"));
const CredLab = lazy(() => import("@/features/credibility/CredibilityLab"));
const DataQuality = lazy(() => import("@/features/cleaning/DataQualityCenter"));
const Portfolio = lazy(() => import("@/features/portfolio/PortfolioSimulator"));
const Decisions = lazy(() => import("@/features/decisions/DecisionsPage"));
const Backtests = lazy(() => import("@/features/backtesting/BacktestingLab"));
const BacktestDetail = lazy(() => import("@/features/backtesting/BacktestDetail"));
const Training = lazy(() => import("@/features/training/ModelTraining"));
const Experiments = lazy(() => import("@/features/experiments/ExperimentTracker"));
const Reports = lazy(() => import("@/features/reports/ReportsPage"));
const Sources = lazy(() => import("@/features/sources/DataSourcesPage"));
const Alerts = lazy(() => import("@/features/alerts/AlertsPage"));
const SettingsPage = lazy(() => import("@/features/settings/SettingsPage"));
const Audit = lazy(() => import("@/features/audit/AuditPage"));
const Support = lazy(() => import("@/features/support/SupportPage"));
const Admin = lazy(() => import("@/features/admin/AdminPage"));

class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div className="mx-auto max-w-lg p-10 text-center">
          <h2 className="text-lg font-semibold">This page crashed</h2>
          <p className="mt-2 text-sm text-muted-foreground">{this.state.error.message}</p>
          <Button className="mt-4" onClick={() => this.setState({ error: null })}>Try again</Button>
        </div>
      );
    }
    return this.props.children;
  }
}

function Protected({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const loc = useLocation();
  if (status === "loading") return <div className="p-10"><LoadingBlock rows={6} /></div>;
  if (status === "anonymous") return <Navigate to={`/login?next=${encodeURIComponent(loc.pathname + loc.search)}`} replace />;
  return <>{children}</>;
}

function PublicOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  if (status === "authenticated") return <Navigate to="/app" replace />;
  return <>{children}</>;
}

const page = (el: ReactNode) => <ErrorBoundary><Suspense fallback={<LoadingBlock rows={8} />}>{el}</Suspense></ErrorBoundary>;

export function App() {
  return (
    <Suspense fallback={<div className="p-10"><LoadingBlock rows={6} /></div>}>
      <Routes>
        <Route path="/" element={page(<Landing />)} />
        <Route path="/login" element={<PublicOnly>{page(<Login />)}</PublicOnly>} />
        <Route path="/register" element={<PublicOnly>{page(<Register />)}</PublicOnly>} />
        <Route path="/reset-password" element={page(<Reset />)} />
        <Route path="/app" element={<Protected><AppShell /></Protected>}>
          <Route index element={page(<Overview />)} />
          <Route path="market" element={page(<Market />)} />
          <Route path="markets" element={page(<Markets />)} />
          <Route path="stocks" element={page(<Stocks />)} />
          <Route path="stocks/:id" element={page(<StockDetail />)} />
          <Route path="watchlist" element={page(<Watchlist />)} />
          <Route path="news" element={page(<News />)} />
          <Route path="credibility" element={page(<CredLab />)} />
          <Route path="data-quality" element={page(<DataQuality />)} />
          <Route path="portfolio" element={page(<Portfolio />)} />
          <Route path="decisions" element={page(<Decisions />)} />
          <Route path="backtests" element={page(<Backtests />)} />
          <Route path="backtests/:id" element={page(<BacktestDetail />)} />
          <Route path="training" element={page(<Training />)} />
          <Route path="experiments" element={page(<Experiments />)} />
          <Route path="reports" element={page(<Reports />)} />
          <Route path="data-sources" element={page(<Sources />)} />
          <Route path="alerts" element={page(<Alerts />)} />
          <Route path="settings" element={page(<SettingsPage />)} />
          <Route path="audit" element={page(<Audit />)} />
          <Route path="support" element={page(<Support />)} />
          <Route path="admin" element={page(<Admin />)} />
        </Route>
        <Route path="*" element={<div className="p-10 text-center"><h1 className="text-xl font-semibold">Page not found</h1><a className="text-primary" href="/">Go home</a></div>} />
      </Routes>
    </Suspense>
  );
}
