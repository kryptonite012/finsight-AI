import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Ban, Download, FileText } from "lucide-react";
import { api, download } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useLiveJob } from "@/lib/events";
import { useTheme } from "@/lib/theme";
import { date, fixed, money, number, pct, toneOf } from "@/lib/format";
import { seriesColor } from "@/lib/utils";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/form";
import { Badge, DemoBadge, EmptyState, ErrorState, LoadingBlock, Notice, Progress, StatusBadge } from "@/components/ui/feedback";
import { Tabs, TabsContent, TabsList, TabsTrigger, Tip } from "@/components/ui/overlay";
import { KV, PageHeader, Stat } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { AllocationChart, BarSeriesChart, LineSeriesChart, MonthlyHeatmap } from "@/components/charts";

const METRIC_ROWS: [string, string, (v: any) => string][] = [
  ["cumulative_return", "Cumulative return", (v) => pct(v, 1)], ["annualized_return", "Annualised return", (v) => pct(v, 1)],
  ["annualized_volatility", "Annualised volatility", (v) => pct(v, 1)], ["sharpe", "Sharpe (net, rf adj.)", (v) => fixed(v)],
  ["sortino", "Sortino", (v) => fixed(v)], ["max_drawdown", "Max drawdown", (v) => pct(v, 1)], ["calmar", "Calmar", (v) => fixed(v)],
  ["max_drawdown_duration_days", "Max DD duration (days)", (v) => number(v)], ["win_rate", "Win rate (days)", (v) => pct(v, 1)],
  ["n_trades", "Trades", (v) => number(v)], ["total_turnover", "Total turnover", (v) => fixed(v)], ["total_costs", "Transaction costs", (v) => money(v)],
  ["costs_pct_of_avg_value", "Costs % avg value", (v) => pct(v, 2)], ["excess_return", "Excess vs benchmark", (v) => pct(v, 1)],
  ["tracking_error", "Tracking error", (v) => pct(v, 1)], ["information_ratio", "Information ratio", (v) => fixed(v)],
  ["avg_exposure", "Avg exposure", (v) => pct(v, 0)], ["avg_cash_weight", "Avg cash", (v) => pct(v, 0)],
];

export default function BacktestDetail() {
  const { id } = useParams();
  const nav = useNavigate();
  const { resolved } = useTheme();
  const bt = useQuery({ queryKey: ["backtest", id], queryFn: () => api(`/backtests/${id}`),
    refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 3000 : false) });
  const live = useLiveJob(bt.data?.job_id);
  const done = bt.data?.status === "succeeded";
  const metrics = useQuery({ queryKey: ["backtest", id, "metrics"], queryFn: () => api(`/backtests/${id}/metrics`), enabled: done });
  const series = useQuery({ queryKey: ["backtest", id, "series"], queryFn: () => api(`/backtests/${id}/series`, { query: { max_points: 500 } }), enabled: done });
  const [tradeStrat, setTradeStrat] = useState("");
  const [tradePage, setTradePage] = useState(1);
  const trades = useQuery({ queryKey: ["backtest", id, "trades", tradeStrat, tradePage], enabled: done, placeholderData: keepPreviousData,
    queryFn: () => api(`/backtests/${id}/trades`, { query: { strategy: tradeStrat, page: tradePage, page_size: 20 } }) });
  const [heatStrat, setHeatStrat] = useState("");
  const [allocStrat, setAllocStrat] = useState("");
  const [hidden, setHidden] = useState<string[]>([]);
  const cancel = useAction(() => api(`/jobs/${bt.data.job_id}/cancel`, { method: "POST" }), { success: "Cancellation requested", invalidate: [["backtest", id!]] });
  const report = useAction(() => api("/reports", { method: "POST", body: { title: `Backtest report: ${bt.data?.name}`, backtest_id: Number(id) } }), {
    success: "Report generated", onSuccess: (r: any) => nav(`/app/reports?id=${r.id}`),
  });

  const labels: Record<string, string> = bt.data?.summary?.labels ?? {};
  const strategies = Object.keys(labels);
  const merged = useMemo(() => {
    const s = series.data?.series;
    if (!s) return [];
    const byDate: Record<string, any> = {};
    for (const [k, pts] of Object.entries(s) as [string, any[]][]) for (const p of pts) {
      byDate[p.date] ??= { date: p.date };
      byDate[p.date][k] = p.value;
      byDate[p.date][`${k}__dd`] = p.drawdown;
      byDate[p.date][`${k}__exp`] = p.exposure;
      byDate[p.date][`${k}__gate`] = p.gate;
      byDate[p.date][`${k}__costs`] = p.costs;
    }
    return Object.values(byDate).sort((a, b) => (a.date < b.date ? -1 : 1));
  }, [series.data]);

  if (bt.isLoading) return <LoadingBlock rows={10} />;
  if (bt.error) return <ErrorState error={bt.error} onRetry={() => bt.refetch()} />;
  const b = bt.data;
  const visible = [...strategies.filter((s) => !hidden.includes(s)), "__benchmark__"];
  const allSeriesLabels: Record<string, string> = { ...labels, __benchmark__: `Benchmark: ${b.summary?.benchmark?.name ?? ""}` };
  const gated = strategies.filter((s) => merged.some((r) => r[`${s}__gate`] != null));
  const stats = b.statistics ?? {};
  const hs = heatStrat || strategies.find((s) => s === "ppo_credibility") || strategies.find((s) => s === "rule_based") || strategies[0];
  const as = allocStrat || hs;

  return (
    <div className="space-y-4">
      <Link to="/app/backtests" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"><ArrowLeft className="size-3" /> Backtesting Lab</Link>
      <PageHeader title={`#${b.id} ${b.name}`} description={b.summary?.test_period ? `Out-of-sample test period ${date(b.summary.test_period[0])} – ${date(b.summary.test_period[1])} · seed ${b.seed} · code ${b.code_version || "n/a"}` : `Created ${date(b.created_at, true)}`}
        badges={<>{b.data_mode === "demo" ? <DemoBadge /> : <Badge tone="info">{b.summary?.data_classification ?? b.data_mode}</Badge>}<StatusBadge status={live?.status ?? b.status} /></>}
        actions={done ? <>
          <Button variant="secondary" onClick={() => download(`/backtests/${b.id}/export`, { format: "csv" })}><Download /> Series CSV</Button>
          <Button variant="secondary" onClick={() => download(`/backtests/${b.id}/export`, { format: "trades_csv" })}><Download /> Trades CSV</Button>
          <Button variant="secondary" onClick={() => download(`/backtests/${b.id}/export`, { format: "json" })}><Download /> JSON</Button>
          <Button onClick={() => report.mutate()} loading={report.isPending}><FileText /> Create report</Button>
        </> : (b.status === "running" || b.status === "queued") ? <Button variant="destructive" onClick={() => cancel.mutate()} loading={cancel.isPending}><Ban /> Cancel</Button> : null} />

      {(b.status === "queued" || b.status === "running") && (
        <Card><CardBody className="space-y-2">
          <div className="flex justify-between text-sm"><span>{live?.stage || (b.status === "queued" ? "Queued — waiting for a worker" : b.stage ?? "Running")}</span><span className="num">{Math.round((live?.progress ?? b.progress ?? 0) * 100)}%</span></div>
          <Progress value={live?.progress ?? b.progress ?? 0} />
          <p className="text-xs text-muted-foreground">Progress is reported by the worker. You can leave this page; the job continues and you'll be notified.</p>
        </CardBody></Card>
      )}
      {b.status === "failed" && <Notice tone="negative" icon={<AlertTriangle />} title="Backtest failed">{b.error}</Notice>}
      {b.status === "cancelled" && <Notice tone="neutral" title="Backtest cancelled">No results were recorded.</Notice>}
      {done && (
        <>
          {(b.warnings ?? []).map((w: string) => <Notice key={w} tone={w.startsWith("SYNTHETIC") ? "demo" : "warning"} icon={<AlertTriangle />}>{w}</Notice>)}
          {Object.keys(b.summary?.unavailable ?? {}).length > 0 && <Notice tone="warning" title="Strategies not run">{Object.entries(b.summary.unavailable).map(([k, v]) => `${k}: ${v}`).join(" · ")}</Notice>}

          <Card>
            <CardHeader title="Equity curves (net of costs)" description="Single continuous out-of-sample simulation across folds. Click legend chips to hide series."
              actions={<div className="flex flex-wrap gap-1">{strategies.map((s) => (
                <button key={s} type="button" onClick={() => setHidden(hidden.includes(s) ? hidden.filter((x) => x !== s) : [...hidden, s])}
                  className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] ${hidden.includes(s) ? "opacity-40" : ""}`} aria-pressed={!hidden.includes(s)}>
                  <span className="h-2 w-2 rounded-full" style={{ background: seriesColor(s, resolved) }} />{s}</button>))}</div>} />
            <CardBody>{series.isLoading ? <LoadingBlock /> : (
              <LineSeriesChart data={merged} height={340} format={(v) => `₹${(v / 1e5).toFixed(1)}L`} series={visible.map((s) => ({ key: s, label: allSeriesLabels[s] ?? s }))} />)}
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="Performance metrics" description={`Bootstrap 95% CIs (stationary bootstrap, mean block 5 days). Risk-free rate ${pct(b.summary?.risk_free_rate, 1)} p.a. Placebo rows use date-shuffled news.`} />
            {metrics.isLoading ? <LoadingBlock /> : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead><tr className="border-b">
                    <th className="sticky left-0 bg-card px-3 py-2 text-left text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Metric</th>
                    {strategies.map((s) => <th key={s} className="px-3 py-2 text-right text-[11px] font-medium"><Tip content={labels[s]}><span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: seriesColor(s, resolved) }} />{s}</span></Tip></th>)}
                    <th className="px-3 py-2 text-right text-[11px] font-medium text-muted-foreground">Benchmark</th>
                  </tr></thead>
                  <tbody>{METRIC_ROWS.map(([k, l, f]) => (
                    <tr key={k} className="border-b border-border/50">
                      <td className="sticky left-0 bg-card px-3 py-1.5 text-xs text-muted-foreground">{l}</td>
                      {strategies.map((s) => {
                        const m = metrics.data?.metrics?.[s]?.[k];
                        return <td key={s} className="num px-3 py-1.5 text-right text-xs">{f(m?.value)}{m?.ci_low != null && <span className="block text-[10px] text-muted-foreground">[{f(m.ci_low)}, {f(m.ci_high)}]</span>}</td>;
                      })}
                      <td className="num px-3 py-1.5 text-right text-xs text-muted-foreground">{f(metrics.data?.benchmark?.metrics?.[k])}</td>
                    </tr>))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <Tabs defaultValue="risk">
            <TabsList>
              <TabsTrigger value="risk">Drawdown & exposure</TabsTrigger><TabsTrigger value="monthly">Monthly returns</TabsTrigger>
              <TabsTrigger value="alloc">Allocation & costs</TabsTrigger><TabsTrigger value="trades">Trade ledger</TabsTrigger>
              <TabsTrigger value="stats">Statistical validity</TabsTrigger><TabsTrigger value="sens">Sensitivity</TabsTrigger><TabsTrigger value="folds">Folds & config</TabsTrigger>
            </TabsList>
            <TabsContent value="risk">
              <div className="grid gap-4 lg:grid-cols-2">
                <Card><CardHeader title="Drawdown from running peak" /><CardBody>
                  <LineSeriesChart data={merged} format={(v) => `${(v * 100).toFixed(0)}%`} series={strategies.filter((s) => !hidden.includes(s)).map((s) => ({ key: `${s}__dd`, label: s, color: seriesColor(s, resolved) }))} />
                </CardBody></Card>
                <Card><CardHeader title="Equity exposure" description="Share of value invested in assets" /><CardBody>
                  <LineSeriesChart data={merged} yDomain={[0, 1]} format={(v) => `${(v * 100).toFixed(0)}%`} series={strategies.filter((s) => !hidden.includes(s)).map((s) => ({ key: `${s}__exp`, label: s, color: seriesColor(s, resolved) }))} />
                </CardBody></Card>
                {gated.length > 0 && (
                  <Card className="lg:col-span-2"><CardHeader title="Credibility gate multiplier g_t" description="Recorded on rebalance days; 1 = no shrinkage" /><CardBody>
                    <LineSeriesChart data={merged.filter((r) => gated.some((s) => r[`${s}__gate`] != null))} yDomain={[0, 1]} format={(v) => v.toFixed(2)}
                      series={gated.map((s) => ({ key: `${s}__gate`, label: s, color: seriesColor(s, resolved) }))} />
                  </CardBody></Card>
                )}
              </div>
            </TabsContent>
            <TabsContent value="monthly">
              <Card><CardHeader title="Monthly return heatmap" actions={<Select aria-label="Strategy" value={hs} onChange={(e) => setHeatStrat(e.target.value)} className="w-52">{[...strategies, "__benchmark__"].map((s) => <option key={s} value={s}>{s}</option>)}</Select>} />
                <CardBody>{series.data?.monthly_returns?.[hs] ? <MonthlyHeatmap returns={series.data.monthly_returns[hs]} /> : <LoadingBlock />}</CardBody></Card>
            </TabsContent>
            <TabsContent value="alloc">
              <div className="grid gap-4 lg:grid-cols-2">
                <Card className="lg:col-span-2"><CardHeader title="Allocation history" actions={<Select aria-label="Strategy" value={as} onChange={(e) => setAllocStrat(e.target.value)} className="w-52">{strategies.map((s) => <option key={s} value={s}>{s}</option>)}</Select>} />
                  <CardBody>{series.data?.allocations?.[as] ? (() => {
                    const rows = series.data.allocations[as];
                    const keys = Array.from(new Set(rows.flatMap((r: any) => Object.keys(r).filter((k) => k !== "date")))) as string[];
                    const full = rows.map((r: any) => Object.fromEntries([["date", r.date], ...keys.map((k) => [k, r[k] ?? 0])]));
                    return <AllocationChart data={full} keys={[...keys.filter((k) => k !== "CASH"), "CASH"]} />;
                  })() : <LoadingBlock />}</CardBody></Card>
                <Card className="lg:col-span-2"><CardHeader title="Transaction costs per rebalance" description={as} /><CardBody>
                  <BarSeriesChart data={merged.filter((r) => (r[`${as}__costs`] ?? 0) > 0).map((r) => ({ date: r.date, costs: r[`${as}__costs`] }))} xKey="date" yKey="costs" label="Costs (₹)" format={(v) => `₹${Math.round(v)}`} />
                </CardBody></Card>
              </div>
            </TabsContent>
            <TabsContent value="trades">
              <Card>
                <CardHeader title="Trade ledger" description="Decision after close of day t, execution at next open (t+1) with slippage and itemised charges"
                  actions={<Select aria-label="Strategy" value={tradeStrat} onChange={(e) => { setTradeStrat(e.target.value); setTradePage(1); }} className="w-52"><option value="">All strategies</option>{strategies.map((s) => <option key={s} value={s}>{s}</option>)}</Select>} />
                <DataTable loading={trades.isLoading} rows={trades.data?.items} rowKey={(r: any) => r.id} dense
                  page={trades.data ? { page: tradePage, pages: trades.data.pages, total: trades.data.total, onPage: setTradePage } : undefined}
                  columns={[
                    { key: "s", header: "Strategy", cell: (r: any) => <span className="text-xs">{r.strategy}</span> },
                    { key: "d", header: "Decision → exec", cell: (r: any) => <span className="num text-xs">{r.decision_date} → {r.execution_date}</span> },
                    { key: "t", header: "Order", cell: (r: any) => <span className="num text-xs"><Badge tone={r.side === "BUY" ? "info" : "warning"}>{r.side}</Badge> {r.quantity} {r.ticker}</span> },
                    { key: "p", header: "Price", align: "right", cell: (r: any) => <span className="num text-xs">{fixed(r.price)}</span> },
                    { key: "g", header: "Gross", align: "right", cell: (r: any) => <span className="num text-xs">{money(r.gross_value)}</span> },
                    { key: "c", header: "Charges", align: "right", cell: (r: any) => (
                      <Tip content={<span className="num">STT {fixed(r.charges.stt)} · stamp {fixed(r.charges.stamp_duty)} · exch {fixed(r.charges.exchange_txn)} · SEBI {fixed(r.charges.sebi_fee)} · GST {fixed(r.charges.gst)} · {r.charges.schedule_version}</span>}>
                        <span className="num cursor-help text-xs underline decoration-dotted">{money(r.total_charges, true)}</span></Tip>) },
                  ]} />
              </Card>
            </TabsContent>
            <TabsContent value="stats">
              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader title="Deflated Sharpe Ratio" description={`${stats.n_trials} trials counted (${stats.trial_policy})`} />
                  <DataTable rows={Object.entries(stats.dsr ?? {})} rowKey={(r: any) => r[0]} dense columns={[
                    { key: "s", header: "Strategy", cell: (r: any) => <span className="text-xs">{r[0]}</span> },
                    { key: "o", header: "Sharpe", align: "right", cell: (r: any) => <span className="num text-xs">{fixed(r[1].observed_sharpe_annualized)}</span> },
                    { key: "b", header: "SR* (trials)", align: "right", cell: (r: any) => <span className="num text-xs">{fixed(r[1].benchmark_sharpe_annualized)}</span> },
                    { key: "d", header: "DSR", align: "right", sortValue: (r: any) => r[1].dsr, cell: (r: any) => r[1].available ? <Badge tone={r[1].dsr > 0.95 ? "positive" : r[1].dsr > 0.5 ? "warning" : "neutral"}>{fixed(r[1].dsr, 3)}</Badge> : <span className="text-xs text-muted-foreground">{r[1].reason}</span> },
                  ]} />
                  <p className="px-4 pb-3 text-[11px] text-muted-foreground">DSR = probability the true Sharpe exceeds the best expected from the given number of unskilled trials (Bailey & López de Prado).</p>
                </Card>
                <Card>
                  <CardHeader title="Paired comparisons" description="Same days; bootstrap CI of the Sharpe difference" />
                  <DataTable rows={Object.entries(stats.paired ?? {})} rowKey={(r: any) => r[0]} dense columns={[
                    { key: "p", header: "Comparison", cell: (r: any) => <span className="text-xs">{r[0]}</span> },
                    { key: "d", header: "ΔSharpe [95% CI]", align: "right", cell: (r: any) => r[1].available ? <span className="num text-xs">{fixed(r[1].sharpe_diff)} [{fixed(r[1].ci_low)}, {fixed(r[1].ci_high)}]</span> : <span className="text-xs">{r[1].reason}</span> },
                    { key: "pv", header: "p bootstrap (1-sided)", align: "right", cell: (r: any) => <span className="num text-xs">{fixed(r[1].p_value_bootstrap_one_sided, 3)}</span> },
                    { key: "lw", header: "p Ledoit-Wolf (2-sided)", align: "right", cell: (r: any) => r[1].ledoit_wolf?.available
                      ? <Badge tone={r[1].ledoit_wolf.p_value_two_sided < 0.05 ? "positive" : "neutral"}>{fixed(r[1].ledoit_wolf.p_value_two_sided, 3)}</Badge>
                      : <span className="text-xs text-muted-foreground">—</span> },
                  ]} />
                  <p className="px-4 pb-3 text-[11px] text-muted-foreground">Intervals crossing zero mean the difference is not statistically distinguishable on this sample. Ledoit-Wolf: HAC (Newey-West) test of equal Sharpe ratios, robust to heavy tails and autocorrelation (paper H1).</p>
                </Card>
                {Object.entries(stats.event_study ?? {}).map(([pair, es]: [string, any]) => (
                  <Card key={pair} className="lg:col-span-2">
                    <CardHeader title={`Event study (RQ5): ${pair}`}
                      description={`${es.n_events} documented misinformation episode(s) · window ${es.window?.pre_sessions} sessions before the first false item to ${es.window?.post_sessions_after_correction} after the correction`} />
                    {es.n_events === 0 ? <EmptyState title="No contradicted claims about these stocks in the test period" /> : (
                      <>
                        <CardBody className="grid gap-3 sm:grid-cols-3">
                          <Stat label="Mean drawdown reduction" value={pct(es.mean_drawdown_reduction, 2, true)} tone={toneOf(es.mean_drawdown_reduction)} help="Gated minus ungated max drawdown in the window; positive = the gate made drawdowns shallower" />
                          <Stat label="Mean return difference" value={pct(es.mean_return_diff, 2, true)} tone={toneOf(es.mean_return_diff)} />
                          <Stat label="Episodes where gate helped" value={pct(es.share_events_gate_reduced_drawdown, 0)} sub={es.wilcoxon_drawdown_p_one_sided != null ? `Wilcoxon p = ${fixed(es.wilcoxon_drawdown_p_one_sided, 3)}` : "fewer than 6 episodes: no test"} />
                        </CardBody>
                        <DataTable dense maxHeight="320px" rows={es.events} rowKey={(r: any) => `${r.article_id}`} columns={[
                          { key: "t", header: "Stock", cell: (r: any) => <span className="num text-xs">{r.ticker}</span> },
                          { key: "f", header: "First false item", cell: (r: any) => <span className="text-xs">{date(r.first_false)}</span> },
                          { key: "c", header: "Correction", cell: (r: any) => <span className="text-xs">{date(r.correction)}</span> },
                          { key: "g", header: "Gated ret · DD", align: "right", cell: (r: any) => <span className="num text-xs">{pct(r.gated_return, 1)} · {pct(r.gated_max_drawdown, 1)}</span> },
                          { key: "u", header: "Ungated ret · DD", align: "right", cell: (r: any) => <span className="num text-xs">{pct(r.ungated_return, 1)} · {pct(r.ungated_max_drawdown, 1)}</span> },
                        ]} />
                      </>
                    )}
                  </Card>
                ))}
                {(stats.seed_variability ?? []).length > 0 && (
                  <Card className="lg:col-span-2">
                    <CardHeader title="RL seed-to-seed variability" description={`Every trained seed is reported; the policy used per fold is the ${b.config?.seed_selection === "best" ? "best" : "median"} seed by validation Sharpe (paper 3.7: never the luckiest seed).`} />
                    <DataTable dense rows={stats.seed_variability} rowKey={(r: any) => `${r.fold}-${r.algo}-${r.sentiment}-${r.seed}`} columns={[
                      { key: "f", header: "Fold", cell: (r: any) => r.fold }, { key: "a", header: "Policy", cell: (r: any) => `${r.algo} / ${r.sentiment}` },
                      { key: "s", header: "Seed", cell: (r: any) => r.seed },
                      { key: "v", header: "Val Sharpe", align: "right", cell: (r: any) => <span className="num">{fixed(r.val_sharpe)}</span> },
                      { key: "t", header: "Test Sharpe (standalone)", align: "right", cell: (r: any) => <span className="num">{fixed(r.test_sharpe_standalone)}</span> },
                      { key: "e", header: "Episodes · train s", align: "right", cell: (r: any) => <span className="num text-xs">{r.episodes} · {r.train_seconds}</span> },
                      { key: "sel", header: "Selected", cell: (r: any) => (b.folds?.[r.fold]?.selected?.[`${r.algo}/${r.sentiment}`]?.seed === r.seed ? <Badge tone="primary">used</Badge> : "") },
                    ]} />
                  </Card>
                )}
              </div>
            </TabsContent>
            <TabsContent value="sens">
              <div className="grid gap-4 lg:grid-cols-2">
                {stats.sensitivity?.cost_multiplier && (() => {
                  const rows = stats.sensitivity.cost_multiplier;
                  const keys = Array.from(new Set(rows.map((r: any) => r.strategy))) as string[];
                  const data = [0, 0.5, 1, 2, 3].map((m) => Object.fromEntries([["date", `${m}×`], ...keys.map((k) => [k, rows.find((r: any) => r.strategy === k && r.multiplier === m)?.sharpe])]));
                  return <Card><CardHeader title="Cost sensitivity" description="Sharpe vs transaction-cost multiplier (policies fixed)" /><CardBody><LineSeriesChart data={data} format={(v) => v.toFixed(2)} series={keys.map((k) => ({ key: k, label: k }))} /></CardBody></Card>;
                })()}
                {stats.sensitivity?.gate_threshold && (() => {
                  const rows = stats.sensitivity.gate_threshold;
                  const keys = Array.from(new Set(rows.map((r: any) => r.strategy))) as string[];
                  const lows = Array.from(new Set(rows.map((r: any) => r.c_low))) as number[];
                  const data = lows.map((c) => Object.fromEntries([["date", `c_low ${c}`], ...keys.map((k) => [k, rows.find((r: any) => r.strategy === k && r.c_low === c)?.sharpe])]));
                  return <Card><CardHeader title="Credibility-threshold sensitivity" description="Sharpe vs gate lower threshold" /><CardBody><LineSeriesChart data={data} format={(v) => v.toFixed(2)} series={keys.map((k) => ({ key: k, label: k }))} /></CardBody></Card>;
                })()}
                {!stats.sensitivity?.cost_multiplier && !stats.sensitivity?.gate_threshold && <Card className="lg:col-span-2"><EmptyState title="Sensitivity analyses were not requested" /></Card>}
              </div>
            </TabsContent>
            <TabsContent value="folds">
              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader title="Walk-forward folds" description="Scaler fitted on training rows only; embargo separates windows" />
                  <DataTable dense rows={b.folds} rowKey={(r: any) => r.fold} columns={[
                    { key: "f", header: "Fold", cell: (r: any) => r.fold },
                    { key: "t", header: "Train", cell: (r: any) => <span className="num text-xs">{r.train[0]} → {r.train[1]}</span> },
                    { key: "v", header: "Validation", cell: (r: any) => <span className="num text-xs">{r.val[0]} → {r.val[1]}</span> },
                    { key: "x", header: "Test", cell: (r: any) => <span className="num text-xs">{r.test[0]} → {r.test[1]}</span> },
                  ]} />
                </Card>
                <Card><CardHeader title="Configuration (reproducibility)" /><CardBody>
                  <KV cols={1} items={[["Seed", b.seed], ["Code version", b.code_version], ["Cost schedule", b.summary?.cost_schedule], ["Universe", (b.summary?.universe ?? []).join(", ")]]} />
                  <pre className="num mt-3 max-h-80 overflow-auto rounded-md bg-muted p-3 text-[11px]">{JSON.stringify(b.config, null, 2)}</pre>
                </CardBody></Card>
              </div>
            </TabsContent>
          </Tabs>
        </>
      )}
    </div>
  );
}
