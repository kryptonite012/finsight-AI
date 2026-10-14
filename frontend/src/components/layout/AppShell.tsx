import {
  Activity, AlertTriangle, Bell, BookOpenCheck, Bot, BrainCircuit, CandlestickChart, ChevronsLeft, ChevronsRight, Cpu, Database, Download, FileText,
  FlaskConical, Gauge, LayoutDashboard, LifeBuoy, LogOut, Menu as MenuIcon, Monitor, Moon, Newspaper, Radio, ScrollText, Search, Settings,
  Layers, ShieldCheck, Star, Sun, TestTubeDiagonal, TrendingUp, Users, Wallet, X,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useEventStream } from "@/lib/events";
import { DateRangeContext, useActiveJobs, useNotifications, useSystemStatus, type DateRange } from "@/lib/hooks";
import { useTheme } from "@/lib/theme";
import { useInstallPrompt } from "@/lib/install";
import { ago, date } from "@/lib/format";
import { cn } from "@/lib/utils";
import { exchangesOf, symbolHref } from "@/lib/market";
import { TickerStrip } from "@/components/market/widgets";
import { Button } from "@/components/ui/button";
import { Badge, DemoBadge, Progress } from "@/components/ui/feedback";
import { Dialog, Menu, Popover, Tip } from "@/components/ui/overlay";
import { Input, Select } from "@/components/ui/form";

const NAV: { group: string; items: { to: string; label: string; icon: ReactNode; admin?: boolean }[] }[] = [
  { group: "Workspace", items: [
    { to: "/app/markets", label: "Markets", icon: <TrendingUp /> },
    { to: "/app/stocks", label: "All Stocks", icon: <Layers /> },
    { to: "/app", label: "Overview", icon: <LayoutDashboard /> },
    { to: "/app/market", label: "Market Explorer", icon: <CandlestickChart /> },
    { to: "/app/watchlist", label: "Watchlist", icon: <Star /> },
    { to: "/app/portfolio", label: "Portfolio Simulator", icon: <Wallet /> },
    { to: "/app/decisions", label: "AI Decisions", icon: <Bot /> },
  ] },
  { group: "Intelligence", items: [
    { to: "/app/news", label: "News Intelligence", icon: <Newspaper /> },
    { to: "/app/credibility", label: "Credibility Lab", icon: <ShieldCheck /> },
    { to: "/app/data-quality", label: "Data Quality Center", icon: <TestTubeDiagonal /> },
  ] },
  { group: "Research", items: [
    { to: "/app/backtests", label: "Backtesting Lab", icon: <FlaskConical /> },
    { to: "/app/training", label: "Model Training", icon: <BrainCircuit /> },
    { to: "/app/experiments", label: "Experiment Tracker", icon: <BookOpenCheck /> },
    { to: "/app/reports", label: "Research & Reports", icon: <FileText /> },
  ] },
  { group: "System", items: [
    { to: "/app/data-sources", label: "Data Sources", icon: <Database /> },
    { to: "/app/alerts", label: "Alerts", icon: <AlertTriangle /> },
    { to: "/app/audit", label: "Audit Logs", icon: <ScrollText /> },
    { to: "/app/settings", label: "Settings", icon: <Settings /> },
    { to: "/app/support", label: "Help & Support", icon: <LifeBuoy /> },
    { to: "/app/admin", label: "Admin", icon: <Users />, admin: true },
  ] },
];

function Logo({ collapsed }: { collapsed?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <img src="/favicon.svg" alt="" className="h-8 w-8 rounded-lg" />
      {!collapsed && (
        <div className="leading-tight">
          <p className="text-sm font-semibold tracking-tight">FinSight <span className="text-primary">AI</span></p>
          <p className="text-[10px] uppercase tracking-[0.14em] text-muted-foreground">Research terminal</p>
        </div>
      )}
    </div>
  );
}

function NavItem({ item, collapsed, onNavigate }: { item: { to: string; label: string; icon: ReactNode }; collapsed: boolean; onNavigate?: () => void }) {
  return (
    <NavLink to={item.to} end={item.to === "/app"} onClick={onNavigate} aria-label={collapsed ? item.label : undefined}
      className={({ isActive }) => cn(
        "flex items-center gap-3 rounded-md px-3 py-2 text-sm text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground [&_svg]:size-4 [&_svg]:shrink-0",
        isActive && "bg-primary/10 font-medium text-primary hover:bg-primary/15 hover:text-primary",
        collapsed && "justify-center px-0",
      )}>
      {item.icon}
      {!collapsed && <span className="truncate">{item.label}</span>}
    </NavLink>
  );
}

function SideNav({ collapsed, onNavigate }: { collapsed: boolean; onNavigate?: () => void }) {
  const { user } = useAuth();
  return (
    <nav aria-label="Main" className="flex-1 space-y-5 overflow-y-auto px-2 py-4">
      {NAV.map((g) => (
        <div key={g.group}>
          {!collapsed && <p className="mb-1.5 px-3 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground/70">{g.group}</p>}
          <ul className="space-y-0.5">
            {g.items.filter((i) => !i.admin || user?.role === "admin").map((i) => (
              <li key={i.to}>
                {collapsed ? (
                  <Tip content={i.label} side="right"><span className="block"><NavItem item={i} collapsed onNavigate={onNavigate} /></span></Tip>
                ) : <NavItem item={i} collapsed={false} onNavigate={onNavigate} />}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function SymbolSearch() {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const nav = useNavigate();
  useEffect(() => {
    const fn = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, []);
  const { data, isFetching } = useQuery({
    queryKey: ["symbol-search", q],
    queryFn: () => api("/market/symbols", { query: { q, page_size: 12 } }),
    enabled: open,
  });
  const go = (s: any) => {
    setOpen(false);
    setQ("");
    nav(symbolHref(s));
  };
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}
        className="flex h-9 w-full max-w-sm items-center gap-2 rounded-md border bg-background/50 px-3 text-sm text-muted-foreground transition-colors hover:border-primary/40"
        aria-label="Search symbols">
        <Search className="size-4" />
        <span className="flex-1 truncate text-left">Search stocks, indices…</span>
        <kbd className="hidden rounded border bg-muted px-1.5 text-[10px] sm:inline">Ctrl K</kbd>
      </button>
      <Dialog open={open} onOpenChange={setOpen} title="Search stocks & indices" description="Any NSE or BSE company by name, ticker, or index. Demo symbols are fictional.">
        <Input autoFocus placeholder="e.g. Reliance, TCS, HDFC Bank, NIFTY" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Symbol query"
          onKeyDown={(e) => { if (e.key === "Enter" && data?.items?.[0]) go(data.items[0]); }} />
        <ul className="mt-3 max-h-80 space-y-1 overflow-y-auto">
          {isFetching && !data && <li className="text-sm text-muted-foreground">Searching…</li>}
          {data?.items?.map((s: any) => (
            <li key={s.id}>
              <button type="button" onClick={() => go(s)} className="flex w-full items-center justify-between gap-3 rounded-md px-3 py-2 text-left hover:bg-muted">
                <span className="min-w-0">
                  <span className="num font-semibold">{s.ticker}</span>
                  <span className="ml-2 truncate text-sm text-muted-foreground">{s.name}</span>
                </span>
                <span className="flex shrink-0 gap-1">
                  {s.asset_type === "index" && <Badge>index</Badge>}
                  {s.is_demo ? <Badge tone="demo">demo</Badge> : <Badge tone="info">{exchangesOf(s).join(" · ")}</Badge>}
                </span>
              </button>
            </li>
          ))}
          {data && data.items.length === 0 && <li className="text-sm text-muted-foreground">No symbols match.</li>}
        </ul>
      </Dialog>
    </>
  );
}

function JobsPopover() {
  const { data } = useActiveJobs();
  const { jobs: live } = useEventStream();
  const nav = useNavigate();
  const items = (data?.items ?? []).map((j: any) => ({ ...j, ...(live[j.id] ?? {}) }));
  const running = items.filter((j: any) => j.status === "running" || j.status === "queued");
  return (
    <Popover trigger={
      <Button variant="ghost" size="icon" aria-label={`Background jobs (${running.length} active)`} className="relative">
        <Cpu className={cn(running.length && "text-primary")} />
        {running.length > 0 && <span className="absolute right-1 top-1 h-2 w-2 animate-pulse rounded-full bg-primary" />}
      </Button>}>
      <div className="border-b px-4 py-3">
        <p className="text-sm font-semibold">Background jobs</p>
        <p className="text-xs text-muted-foreground">Progress is reported by the worker in real time.</p>
      </div>
      <div className="max-h-80 overflow-y-auto p-2">
        {running.length === 0 && <p className="px-2 py-6 text-center text-sm text-muted-foreground">No active jobs.</p>}
        {running.map((j: any) => (
          <div key={j.id} className="space-y-1.5 rounded-md p-2 hover:bg-muted/50">
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="truncate font-medium">{j.title}</span>
              <span className="num text-xs text-muted-foreground">{Math.round((j.progress ?? 0) * 100)}%</span>
            </div>
            <Progress value={j.progress ?? 0} />
            <p className="truncate text-[11px] text-muted-foreground">{j.status === "queued" ? "Queued — waiting for a worker" : j.stage}</p>
          </div>
        ))}
      </div>
      <div className="border-t p-2"><Button variant="ghost" size="sm" className="w-full" onClick={() => nav("/app/audit?tab=jobs")}>View job history</Button></div>
    </Popover>
  );
}

function NotificationsPopover() {
  const { data } = useNotifications();
  const qc = useQueryClient();
  const nav = useNavigate();
  const unread = data?.unread ?? 0;
  const markAll = async () => {
    await api("/notifications/read-all", { method: "POST" });
    qc.invalidateQueries({ queryKey: ["notifications"] });
  };
  return (
    <Popover trigger={
      <Button variant="ghost" size="icon" aria-label={`Notifications (${unread} unread)`} className="relative">
        <Bell />
        {unread > 0 && <span className="num absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-negative px-1 text-[10px] font-semibold text-white">{unread > 9 ? "9+" : unread}</span>}
      </Button>} className="w-96">
      <div className="flex items-center justify-between border-b px-4 py-3">
        <p className="text-sm font-semibold">Notifications</p>
        <Button variant="link" size="sm" onClick={markAll} disabled={!unread}>Mark all read</Button>
      </div>
      <ul className="max-h-96 overflow-y-auto">
        {(data?.items ?? []).length === 0 && <li className="px-4 py-8 text-center text-sm text-muted-foreground">You're all caught up.</li>}
        {(data?.items ?? []).map((n: any) => (
          <li key={n.id}>
            <button type="button" className={cn("w-full border-b px-4 py-3 text-left hover:bg-muted/50", !n.read && "bg-primary/5")}
              onClick={async () => {
                await api(`/notifications/${n.id}/read`, { method: "POST" });
                qc.invalidateQueries({ queryKey: ["notifications"] });
                if (n.link) nav(n.link);
              }}>
              <div className="flex items-start gap-2">
                {!n.read && <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-primary" />}
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">{n.title}</p>
                  {n.body && <p className="line-clamp-2 text-xs text-muted-foreground">{n.body}</p>}
                  <p className="mt-1 text-[11px] text-muted-foreground">{ago(n.created_at)}</p>
                </div>
              </div>
            </button>
          </li>
        ))}
      </ul>
    </Popover>
  );
}

function ThemeToggle() {
  const { theme, setTheme, resolved } = useTheme();
  return (
    <Menu trigger={<Button variant="ghost" size="icon" aria-label="Theme">{resolved === "dark" ? <Moon /> : <Sun />}</Button>}
      items={[
        { label: `Dark terminal${theme === "dark" ? " ✓" : ""}`, icon: <Moon />, onSelect: () => setTheme("dark") },
        { label: `Light (brightness)${theme === "light" ? " ✓" : ""}`, icon: <Sun />, onSelect: () => setTheme("light") },
        { label: `System${theme === "system" ? " ✓" : ""}`, icon: <Monitor />, onSelect: () => setTheme("system") },
      ]} />
  );
}

function InstallButton() {
  const { canInstall, install } = useInstallPrompt();
  if (!canInstall) return null;
  return (
    <Tip content="Install FinSight as an app on this device (own window and icon, opens from the Start menu, Dock or home screen)">
      <Button variant="outline" size="sm" onClick={install} className="hidden sm:inline-flex"><Download /> Install app</Button>
    </Tip>
  );
}

function StreamIndicator() {
  const { state } = useEventStream();
  const tone = state === "live" ? "bg-positive" : state === "offline" ? "bg-negative" : "bg-warning";
  return (
    <Tip content={state === "live" ? "Live event stream connected (job progress & notifications)" : `Event stream ${state}`}>
      <span className="hidden items-center gap-1.5 text-xs text-muted-foreground lg:inline-flex">
        <Radio className="size-3.5" />
        <span className={cn("h-2 w-2 rounded-full", tone, state !== "live" && "animate-pulse")} />
        {state === "live" ? "Live" : state}
      </span>
    </Tip>
  );
}

function FreshnessIndicator() {
  const { data } = useSystemStatus();
  if (!data) return null;
  const text = data.real_data_loaded ? `Official close to ${date(data.real_last_date)}` : data.demo_data_loaded ? `Demo data to ${date(data.demo_last_date)}` : "No market data";
  return (
    <Tip content="Latest stored daily bar. Intraday quotes on stock pages are refreshed live (unofficial source, may be delayed); official closes come from the NSE/BSE bhavcopies.">
      <span className="hidden items-center gap-1.5 text-xs text-muted-foreground xl:inline-flex"><Activity className="size-3.5" />{text}</span>
    </Tip>
  );
}

function presetRange(p: string): DateRange {
  const end = new Date();
  const start = new Date();
  const years = { "6m": 0.5, "1y": 1, "2y": 2, "5y": 5, all: 25 }[p] ?? 2;
  start.setDate(start.getDate() - Math.round(365 * years));
  return { preset: p, start: p === "all" ? "2000-01-01" : start.toISOString().slice(0, 10), end: end.toISOString().slice(0, 10) };
}

export function AppShell() {
  const { user, logout } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const { data: sys } = useSystemStatus();
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem("fs-sidebar") === "1";
    } catch {
      return false;
    }
  });
  const [mobile, setMobile] = useState(false);
  const [range, setRange] = useState<DateRange>(() => presetRange("all"));
  useEffect(() => setMobile(false), [loc.pathname]);
  const toggle = () => {
    setCollapsed((c) => {
      try {
        localStorage.setItem("fs-sidebar", c ? "0" : "1");
      } catch {
        /* ignore */
      }
      return !c;
    });
  };
  const showDemo = sys?.demo_data_loaded && !sys?.real_data_loaded;
  const ctx = useMemo(() => ({ range, setRange }), [range]);

  return (
    <DateRangeContext.Provider value={ctx}>
      <div className="flex h-full">
        <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-[100] focus:rounded focus:bg-card focus:px-3 focus:py-2">Skip to content</a>
        <aside className={cn("hidden shrink-0 flex-col border-r bg-card/60 transition-[width] duration-200 md:flex", collapsed ? "w-16" : "w-60")}>
          <div className={cn("flex h-14 items-center border-b px-3", collapsed && "justify-center")}><Logo collapsed={collapsed} /></div>
          <SideNav collapsed={collapsed} />
          <div className="border-t p-2">
            <Button variant="ghost" size="sm" className="w-full" onClick={toggle} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
              {collapsed ? <ChevronsRight /> : <><ChevronsLeft /> Collapse</>}
            </Button>
          </div>
        </aside>
        {mobile && (
          <div className="fixed inset-0 z-50 md:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
            <div className="absolute inset-0 bg-black/60" onClick={() => setMobile(false)} />
            <aside className="absolute inset-y-0 left-0 flex w-72 flex-col border-r bg-card animate-fade-in">
              <div className="flex h-14 items-center justify-between border-b px-3"><Logo /><Button variant="ghost" size="icon" aria-label="Close menu" onClick={() => setMobile(false)}><X /></Button></div>
              <SideNav collapsed={false} onNavigate={() => setMobile(false)} />
            </aside>
          </div>
        )}
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-40 flex h-14 items-center gap-2 border-b bg-background/85 px-3 backdrop-blur md:px-5">
            <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open menu" onClick={() => setMobile(true)}><MenuIcon /></Button>
            <div className="min-w-0 flex-1"><SymbolSearch /></div>
            <Tip content="Global date range for charts and news">
              <span className="hidden sm:block">
                <Select aria-label="Date range" value={range.preset} onChange={(e) => setRange(presetRange(e.target.value))} className="h-8 w-28 text-xs">
                  <option value="6m">6 months</option><option value="1y">1 year</option><option value="2y">2 years</option>
                  <option value="5y">5 years</option><option value="all">All</option>
                </Select>
              </span>
            </Tip>
            <FreshnessIndicator />
            <StreamIndicator />
            {showDemo && <DemoBadge className="hidden sm:inline-flex" />}
            <JobsPopover />
            <NotificationsPopover />
            <InstallButton />
            <ThemeToggle />
            <Menu trigger={
              <button type="button" className="flex items-center gap-2 rounded-full p-0.5 hover:ring-2 hover:ring-border" aria-label="User menu">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-primary to-accent text-xs font-semibold text-primary-foreground">
                  {(user?.full_name || user?.email || "?").slice(0, 1).toUpperCase()}
                </span>
              </button>}
              items={[
                { label: <span className="flex flex-col"><span className="text-sm">{user?.full_name || "Account"}</span><span className="text-xs text-muted-foreground">{user?.email} · {user?.role}</span></span>, onSelect: () => nav("/app/settings") },
                "sep",
                { label: "Settings", icon: <Settings />, onSelect: () => nav("/app/settings") },
                { label: "Help & Support", icon: <LifeBuoy />, onSelect: () => nav("/app/support") },
                { label: "Data quality", icon: <Gauge />, onSelect: () => nav("/app/data-quality") },
                "sep",
                { label: "Sign out", icon: <LogOut />, danger: true, onSelect: async () => { await logout(); nav("/login"); } },
              ]} />
          </header>
          <TickerStrip />
          {showDemo && (
            <div className="flex items-center justify-center gap-2 border-b border-demo/30 bg-demo/5 px-4 py-1.5 text-center text-[11px] text-demo">
              <FlaskConical className="size-3.5 shrink-0" />
              DEMO DATA — fictional companies on a synthetic exchange. Simulated portfolios only; nothing here is real market information or investment advice.
            </div>
          )}
          <main id="main" className="flex-1 overflow-y-auto">
            <div className="mx-auto w-full max-w-[1600px] px-4 py-5 md:px-6 md:py-6 animate-fade-in" key={loc.pathname}>
              <Outlet />
            </div>
          </main>
        </div>
      </div>
    </DateRangeContext.Provider>
  );
}
