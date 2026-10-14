import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { FlaskConical, Play, Plus, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAction, usePreferences } from "@/lib/hooks";
import { useEventStream } from "@/lib/events";
import { date, fixed, pct } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox, Field, Input, Select } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock, Notice, Progress, StatusBadge } from "@/components/ui/feedback";
import { ConfirmDialog } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";

function NewBacktest({ onCreated }: { onCreated: (id: number) => void }) {
  const [sp] = useSearchParams();
  const cfgQ = useQuery({ queryKey: ["rl", "configurations"], queryFn: () => api("/rl/configurations") });
  const algos = useQuery({ queryKey: ["rl", "algorithms"], queryFn: () => api("/rl/algorithms") });
  const exps = useQuery({ queryKey: ["experiments"], queryFn: () => api("/experiments") });
  const sched = useQuery({ queryKey: ["cost-schedules"], queryFn: () => api("/portfolios/cost-schedules") });
  const syms = useQuery({ queryKey: ["market", "symbols", "real-user"], queryFn: () => api("/market/symbols", { query: { page_size: 200, asset_type: "equity", with_data: true } }) });
  const prefs = usePreferences();
  const [name, setName] = useState("Demo walk-forward");
  const [experiment, setExperiment] = useState<string>(sp.get("experiment") ?? "");
  const [cfg, setCfg] = useState<any>(null);
  const [preset, setPreset] = useState("quick_demo");
  const [mode, setMode] = useState("demo");
  const [tickers, setTickers] = useState<string[]>([]);
  const [seed, setSeed] = useState(7);
  useEffect(() => {
    if (cfgQ.data && !cfg) {
      const d = structuredClone(cfgQ.data.default);
      Object.assign(d, cfgQ.data.presets.quick_demo.config);
      if (prefs.data) {
        d.gate = { ...d.gate, enabled: prefs.data.gate_enabled, c_low: prefs.data.c_low, c_high: prefs.data.c_high, g_min: prefs.data.g_min, c_no_news: prefs.data.c_no_news };
        d.costs = { schedule: prefs.data.cost_schedule, slippage_bps: prefs.data.slippage_bps };
      }
      setCfg(d);
    }
  }, [cfgQ.data, cfg, prefs.data]);
  const create = useAction(() => {
    const body = { ...cfg, universe: mode === "demo" ? { mode } : { mode, tickers } };
    return api("/backtests", { method: "POST", body: { name, seed, experiment_id: experiment ? Number(experiment) : null, config: { ...body, seeds: body.seeds.length ? body.seeds : [seed] } } });
  }, { success: "Backtest queued — running in the background worker", invalidate: [["backtests"]], onSuccess: (r: any) => onCreated(r.resource_id) });

  if (cfgQ.isLoading || !cfg) return <LoadingBlock rows={8} />;
  const set = (k: string, v: any) => setCfg({ ...cfg, [k]: v });
  const setIn = (k: string, sub: string, v: any) => setCfg({ ...cfg, [k]: { ...cfg[k], [sub]: v } });
  const applyPreset = (p: string) => {
    setPreset(p);
    setCfg({ ...cfg, ...cfgQ.data.presets[p].config });
  };
  const toggleStrategy = (k: string) => set("strategies", cfg.strategies.includes(k) ? cfg.strategies.filter((x: string) => x !== k) : [...cfg.strategies, k]);
  const rlSelected = cfg.strategies.some((s: string) => s.startsWith("ppo") || s.startsWith("dqn"));
  const available = (syms.data?.items ?? []).filter((s: any) => (mode === "real" ? !s.is_demo && !s.exchange.startsWith("USER") : mode === "user" ? s.exchange.startsWith("USER") : false));

  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Name" htmlFor="bn" className="sm:col-span-2"><Input id="bn" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Preset" htmlFor="bp"><Select id="bp" value={preset} onChange={(e) => applyPreset(e.target.value)}>
          {Object.entries(cfgQ.data.presets).map(([k, v]: any) => <option key={k} value={k}>{v.label}</option>)}</Select></Field>
        <Field label="Experiment (tracks trials)" htmlFor="be"><Select id="be" value={experiment} onChange={(e) => setExperiment(e.target.value)}>
          <option value="">None</option>{exps.data?.map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select></Field>
      </div>

      <section>
        <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Strategies & baselines</p>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {(algos.data?.strategies ?? []).map((s: any) => (
            <label key={s.key} className={`flex cursor-pointer items-start gap-2 rounded-md border p-2.5 text-sm transition-colors ${cfg.strategies.includes(s.key) ? "border-primary/50 bg-primary/5" : "hover:bg-muted/40"}`}>
              <input type="checkbox" className="mt-0.5 accent-[hsl(var(--primary))]" checked={cfg.strategies.includes(s.key)} onChange={() => toggleStrategy(s.key)} />
              <span><span className="num text-xs font-medium">{s.key}</span><span className="block text-[11px] text-muted-foreground">{s.label}</span></span>
            </label>
          ))}
        </div>
        {rlSelected && !algos.data?.rl_available && <Notice tone="warning">RL is unavailable on this server: {algos.data?.rl_status}. RL strategies will be reported as unavailable.</Notice>}
      </section>

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Universe" htmlFor="bu"><Select id="bu" value={mode} onChange={(e) => { setMode(e.target.value); setTickers([]); }}>
          <option value="demo">Demo universe (10 synthetic stocks)</option><option value="real">Real NSE symbols (imported)</option><option value="user">My uploaded data</option></Select></Field>
        <Field label="Start date" htmlFor="bs"><Input id="bs" type="date" value={cfg.start_date ?? ""} onChange={(e) => set("start_date", e.target.value || null)} /></Field>
        <Field label="End date" htmlFor="bend"><Input id="bend" type="date" value={cfg.end_date ?? ""} onChange={(e) => set("end_date", e.target.value || null)} /></Field>
        <Field label="Starting capital (₹)" htmlFor="bc"><Input id="bc" type="number" value={cfg.initial_capital} onChange={(e) => set("initial_capital", Number(e.target.value))} /></Field>
        {mode !== "demo" && (
          <div className="sm:col-span-2 lg:col-span-4">
            <p className="mb-1 text-xs text-muted-foreground">Select 2–30 symbols with imported data ({available.length} available)</p>
            {available.length === 0 ? <Notice tone="warning">No {mode === "real" ? "imported real" : "uploaded"} price data yet. Import via Data Sources or the Data Quality Center.</Notice> : (
              <div className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto">{available.map((s: any) => (
                <button key={s.id} type="button" onClick={() => setTickers(tickers.includes(s.ticker) ? tickers.filter((t) => t !== s.ticker) : [...tickers, s.ticker])}
                  className={`num rounded border px-2 py-0.5 text-xs ${tickers.includes(s.ticker) ? "border-primary bg-primary/10 text-primary" : ""}`}>{s.ticker}</button>))}</div>
            )}
          </div>
        )}
      </section>

      <section className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {[["train_days", "Train days"], ["val_days", "Validation days"], ["test_days", "Test days / fold"], ["embargo_days", "Embargo days"], ["rebalance_every", "Rebalance every (days)"], ["max_folds", "Max folds"]].map(([k, l]) => (
          <Field key={k} label={l} htmlFor={k}><Input id={k} type="number" value={cfg[k]} onChange={(e) => set(k, Number(e.target.value))} /></Field>
        ))}
      </section>

      {rlSelected && (
        <section className="grid gap-3 sm:grid-cols-3 lg:grid-cols-4">
          <Field label="RL timesteps per model" htmlFor="ts" hint="CPU-friendly: 3k–15k for demos"><Input id="ts" type="number" value={cfg.timesteps} onChange={(e) => set("timesteps", Number(e.target.value))} /></Field>
          <Field label="Seeds (comma-separated)" htmlFor="sd" hint="Best by validation Sharpe is used; all are reported"><Input id="sd" value={cfg.seeds.join(",")} onChange={(e) => set("seeds", e.target.value.split(",").map((x) => Number(x.trim())).filter((x) => Number.isFinite(x)))} /></Field>
          <Field label="Drawdown penalty γ_dd" htmlFor="gd"><Input id="gd" type="number" step="0.1" value={cfg.gamma_dd} onChange={(e) => set("gamma_dd", Number(e.target.value))} /></Field>
          <Field label="Run seed" htmlFor="rs"><Input id="rs" type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></Field>
        </section>
      )}

      <section className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-3 rounded-lg border p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Credibility gate</p>
          <Checkbox id="ge" label="Enable gate for gated strategies" checked={cfg.gate.enabled} onChange={(v) => setIn("gate", "enabled", v)} />
          <div className="grid grid-cols-2 gap-2">
            {[["c_low", "c_low"], ["c_high", "c_high"], ["g_min", "g_min"], ["c_no_news", "c (no news)"]].map(([k, l]) => (
              <Field key={k} label={l} htmlFor={`g-${k}`}><Input id={`g-${k}`} type="number" step="0.05" min={0} max={1} value={cfg.gate[k]} onChange={(e) => setIn("gate", k, Number(e.target.value))} /></Field>))}
          </div>
        </div>
        <div className="space-y-3 rounded-lg border p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Risk constraints</p>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Max position" htmlFor="c1"><Input id="c1" type="number" step="0.05" value={cfg.constraints.max_position_weight} onChange={(e) => setIn("constraints", "max_position_weight", Number(e.target.value))} /></Field>
            <Field label="Max exposure" htmlFor="c2"><Input id="c2" type="number" step="0.05" value={cfg.constraints.max_exposure} onChange={(e) => setIn("constraints", "max_exposure", Number(e.target.value))} /></Field>
            <Field label="Cash reserve" htmlFor="c3"><Input id="c3" type="number" step="0.05" value={cfg.constraints.cash_reserve} onChange={(e) => setIn("constraints", "cash_reserve", Number(e.target.value))} /></Field>
            <Field label="Max turnover" htmlFor="c4"><Input id="c4" type="number" step="0.05" placeholder="none" value={cfg.constraints.max_turnover ?? ""} onChange={(e) => setIn("constraints", "max_turnover", e.target.value ? Number(e.target.value) : null)} /></Field>
          </div>
        </div>
        <div className="space-y-3 rounded-lg border p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Costs & statistics</p>
          <Field label="Cost schedule" htmlFor="cs"><Select id="cs" value={cfg.costs.schedule} onChange={(e) => setIn("costs", "schedule", e.target.value)}>{sched.data?.map((s: any) => <option key={s.name} value={s.name}>{s.name}</option>)}</Select></Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Slippage (bps)" htmlFor="sl"><Input id="sl" type="number" value={cfg.costs.slippage_bps} onChange={(e) => setIn("costs", "slippage_bps", Number(e.target.value))} /></Field>
            <Field label="Risk-free (annual)" htmlFor="rf"><Input id="rf" type="number" step="0.005" value={cfg.risk_free_rate} onChange={(e) => set("risk_free_rate", Number(e.target.value))} /></Field>
          </div>
          {[["bootstrap", "Bootstrap CIs"], ["placebo", "Shuffled-news placebo"], ["cost_sensitivity", "Cost sensitivity"], ["threshold_sensitivity", "Gate-threshold sensitivity"]].map(([k, l]) => (
            <Checkbox key={k} id={`an-${k}`} label={l} checked={!!cfg.analyses[k]} onChange={(v) => setIn("analyses", k, v)} />))}
        </div>
      </section>

      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={() => create.mutate()} loading={create.isPending} disabled={!cfg.strategies.length || (mode !== "demo" && tickers.length < 2)}><Play /> Run backtest</Button>
        <p className="text-xs text-muted-foreground">Runs in a background worker; progress streams live and survives page reloads.</p>
      </div>
    </div>
  );
}

export default function BacktestingLab() {
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const [page, setPage] = useState(1);
  const [showNew, setShowNew] = useState(!!sp.get("experiment"));
  const [del, setDel] = useState<number | null>(null);
  const { jobs } = useEventStream();
  const list = useQuery({ queryKey: ["backtests", page], queryFn: () => api("/backtests", { query: { page, page_size: 20 } }), placeholderData: keepPreviousData, refetchInterval: 15000 });
  const remove = useAction((id: number) => api(`/backtests/${id}`, { method: "DELETE" }), { success: "Backtest deleted", invalidate: [["backtests"]], onSuccess: () => setDel(null) });
  return (
    <div className="space-y-4">
      <PageHeader title="Backtesting Lab" description="Walk-forward, cost-aware, leakage-controlled evaluation of baselines, rule-based and RL strategies."
        actions={<Button onClick={() => setShowNew((s) => !s)}><Plus /> {showNew ? "Hide form" : "New backtest"}</Button>} />
      {showNew && (
        <Card><CardHeader title="Configure experiment" icon={<FlaskConical />} description="Same data, windows, capital and costs for every compared strategy." /><CardBody><NewBacktest onCreated={(id) => nav(`/app/backtests/${id}`)} /></CardBody></Card>
      )}
      <Card>
        <CardHeader title="Backtests" />
        {list.error ? <ErrorState error={list.error} /> : (
          <DataTable loading={list.isLoading} rows={list.data?.items} rowKey={(r: any) => r.id} onRowClick={(r: any) => nav(`/app/backtests/${r.id}`)}
            page={list.data ? { page, pages: list.data.pages, total: list.data.total, onPage: setPage } : undefined}
            empty={<EmptyState icon={<FlaskConical />} title="No backtests yet" action={<Button onClick={() => setShowNew(true)}>Configure a backtest</Button>} />}
            columns={[
              { key: "n", header: "Name", cell: (r: any) => <div><p className="text-sm font-medium">#{r.id} {r.name}</p><p className="text-[11px] text-muted-foreground">{(r.strategies ?? []).join(", ")}</p></div> },
              { key: "d", header: "Data", cell: (r: any) => <Badge tone={r.data_mode === "demo" ? "demo" : "info"}>{r.data_mode}</Badge> },
              { key: "s", header: "Status", cell: (r: any) => {
                const lj = r.job_id ? jobs[r.job_id] : undefined;
                const st = lj?.status ?? r.status;
                return <div className="w-36 space-y-1"><StatusBadge status={st} />{(st === "running" || st === "queued") && <Progress value={lj?.progress ?? r.progress ?? 0} />}</div>;
              } },
              { key: "h", header: "Best Sharpe (OOS)", align: "right", cell: (r: any) => {
                const e = Object.entries(r.headline ?? {}).filter(([k]) => !k.endsWith("placebo")).sort((a: any, b: any) => (b[1].sharpe ?? -9) - (a[1].sharpe ?? -9))[0] as any;
                return e ? <span className="num text-xs">{e[0]}: {fixed(e[1].sharpe)} · {pct(e[1].cumulative_return, 1)}</span> : "—";
              } },
              { key: "c", header: "Created", hideOnMobile: true, cell: (r: any) => <span className="text-xs">{date(r.created_at, true)}</span> },
              { key: "x", header: "", align: "right", cell: (r: any) => <Button size="icon-sm" variant="ghost" aria-label="Delete" onClick={(e) => { e.stopPropagation(); setDel(r.id); }}><Trash2 /></Button> },
            ]} />
        )}
      </Card>
      <ConfirmDialog open={del !== null} onOpenChange={(o) => !o && setDel(null)} title="Delete backtest?" destructive confirmLabel="Delete"
        description="Results, trades and decisions of this backtest are deleted." onConfirm={() => del && remove.mutate(del)} loading={remove.isPending} />
    </div>
  );
}
