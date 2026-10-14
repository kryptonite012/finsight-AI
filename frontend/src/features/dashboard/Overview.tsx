import { Activity, ArrowUpRight, Bot, Cpu, Database, FlaskConical, Newspaper, ShieldCheck, Sparkles, Wallet } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { useEventStream } from "@/lib/events";
import { ago, compactMoney, date, money, pct, toneOf } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge, CredibilityBadge, DemoBadge, EmptyState, ErrorState, LoadingBlock, Notice, Progress, SentimentBadge, StatusBadge } from "@/components/ui/feedback";
import { PageHeader, Stat } from "@/components/ui/page";
import type { NewsRow } from "@/lib/types";

function NewsList({ items }: { items: NewsRow[] }) {
  const nav = useNavigate();
  if (!items.length) return <p className="py-6 text-center text-sm text-muted-foreground">No articles yet.</p>;
  return (
    <ul className="divide-y">
      {items.map((n) => (
        <li key={n.id}>
          <button type="button" onClick={() => nav(`/app/news?article=${n.id}`)} className="w-full px-4 py-2.5 text-left hover:bg-muted/40">
            <p className="line-clamp-1 text-sm">{n.title}</p>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
              <CredibilityBadge status={n.credibility?.status} />
              <SentimentBadge label={n.sentiment?.label} />
              <span>{n.tickers.join(", ")}</span>
              <span>· {date(n.first_seen_at)}</span>
            </div>
          </button>
        </li>
      ))}
    </ul>
  );
}

export default function Overview() {
  const { user } = useAuth();
  const nav = useNavigate();
  const { jobs: live } = useEventStream();
  const q = useQuery({ queryKey: ["overview"], queryFn: () => api("/dashboard/overview"), refetchInterval: 30_000 });
  const loadDemo = useAction(() => api("/system/demo/load", { method: "POST" }), { success: "Demo data load started", invalidate: [["overview"], ["jobs"]] });

  if (q.isLoading) return <LoadingBlock rows={10} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  const pf = d.portfolio;
  const v = pf?.valuation;
  const sys = d.system;

  return (
    <div className="space-y-5">
      <PageHeader
        title={`Good ${new Date().getHours() < 12 ? "morning" : new Date().getHours() < 17 ? "afternoon" : "evening"}${user?.full_name ? `, ${user.full_name.split(" ")[0]}` : ""}`}
        description="Your research terminal at a glance. All portfolio figures are simulated."
        badges={sys.demo_data_loaded && !sys.real_data_loaded ? <DemoBadge /> : undefined}
        actions={<>
          <Link to="/app/backtests"><Button variant="secondary"><FlaskConical /> New backtest</Button></Link>
          <Link to="/app/decisions"><Button><Sparkles /> Generate AI decision</Button></Link>
        </>}
      />

      {!sys.demo_data_loaded && !sys.real_data_loaded && (
        <Notice tone="warning" title="No market data yet" icon={<Database />}>
          Load the synthetic demo dataset to explore every feature offline, or import real data from Data Sources.
          <div className="mt-2 flex gap-2">
            <Button size="sm" onClick={() => loadDemo.mutate()} loading={loadDemo.isPending}>Load demo dataset</Button>
            <Link to="/app/data-sources"><Button size="sm" variant="secondary">Data sources</Button></Link>
          </div>
        </Notice>
      )}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {v ? (
          <>
            <Stat label="Portfolio value" icon={<Wallet />} value={compactMoney(v.total_value)} sub={<span>{pf.name} · {pf.price_basis}</span>} />
            <Stat label="Daily change" value={pf.daily_change_pct === null ? "—" : pct(pf.daily_change_pct, 2, true)} tone={toneOf(pf.daily_change)}
              sub={money(pf.daily_change)} help="Change in holdings value between the last two available closes." />
            <Stat label="Return since inception" value={pct(v.total_return, 2, true)} tone={toneOf(v.total_return)}
              sub={pf.benchmark_return_since_inception !== null ? `Benchmark ${pct(pf.benchmark_return_since_inception, 2, true)}` : "Benchmark n/a"} />
            <Stat label="Cash · exposure" value={`${pct(v.cash_weight, 1)} · ${pct(v.exposure, 1)}`} sub={`Costs paid ${money(v.total_costs)} · max DD ${pf.max_drawdown_recorded === null ? "n/a" : pct(pf.max_drawdown_recorded)}`} />
          </>
        ) : (
          <Card className="sm:col-span-2 xl:col-span-4">
            <EmptyState icon={<Wallet />} title="No paper portfolio yet" description="Create a simulated portfolio to track value, cash, exposure and drawdown."
              action={<Button onClick={() => nav("/app/portfolio")}>Create paper portfolio</Button>} />
          </Card>
        )}
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader title="Recent AI decisions" icon={<Bot />} description="Simulated research outputs with gate and constraint trace"
            actions={<Link to="/app/decisions"><Button size="sm" variant="ghost">View all <ArrowUpRight /></Button></Link>} />
          {d.decisions.length ? (
            <ul className="divide-y">
              {d.decisions.map((x: any) => (
                <li key={x.id}>
                  <button type="button" className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left hover:bg-muted/40" onClick={() => nav(`/app/decisions?id=${x.id}`)}>
                    <div className="min-w-0">
                      <p className="text-sm font-medium">{x.strategy} <span className="text-muted-foreground">· {x.model_version}</span></p>
                      <p className="line-clamp-1 text-xs text-muted-foreground">{x.rationale}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      {x.gate?.multiplier !== undefined && <Badge tone={x.gate.multiplier < 1 ? "warning" : "neutral"}>gate {Number(x.gate.multiplier).toFixed(2)}</Badge>}
                      <span className="text-xs text-muted-foreground">{date(x.data_cutoff)}</span>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          ) : <EmptyState icon={<Bot />} title="No decisions yet" description="Run a backtest or generate a recommendation for your paper portfolio." />}
        </Card>

        <Card>
          <CardHeader title="Background jobs" icon={<Cpu />} description="Live progress from the worker" />
          <CardBody className="space-y-3">
            {d.jobs.length === 0 && <p className="text-sm text-muted-foreground">No active jobs.</p>}
            {d.jobs.map((j: any) => {
              const lj = { ...j, ...(live[j.id] ?? {}) };
              return (
                <div key={j.id} className="space-y-1">
                  <div className="flex justify-between text-sm"><span className="truncate">{lj.title}</span><StatusBadge status={lj.status} /></div>
                  <Progress value={lj.progress ?? 0} />
                  <p className="truncate text-[11px] text-muted-foreground">{lj.stage || "waiting for worker"}</p>
                </div>
              );
            })}
          </CardBody>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Recently verified news" icon={<ShieldCheck />} description="Supported by primary-source evidence or calibrated model"
            actions={<Link to="/app/news?status=verified"><Button size="sm" variant="ghost">Open feed</Button></Link>} />
          <NewsList items={d.news.verified} />
        </Card>
        <Card>
          <CardHeader title="Unverified & flagged news" icon={<Newspaper />} description="Insufficient evidence, suspect or contradicted — model assessments, not accusations"
            actions={<Link to="/app/news?status=suspect"><Button size="sm" variant="ghost">Review</Button></Link>} />
          <NewsList items={d.news.unverified} />
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader title="Data-source health" icon={<Database />} actions={<Link to="/app/data-sources"><Button size="sm" variant="ghost">Manage</Button></Link>} />
          <ul className="divide-y text-sm">
            {d.sources.map((s: any) => (
              <li key={s.key} className="flex items-center justify-between gap-2 px-4 py-2">
                <span className="truncate">{s.name}</span>
                <span className="flex items-center gap-2"><span className="hidden text-[11px] text-muted-foreground sm:inline">{s.freshness.state === "never" ? "never fetched" : ago(new Date(Date.now() - s.freshness.age_minutes * 60000).toISOString())}</span><StatusBadge status={s.status} /></span>
              </li>
            ))}
          </ul>
        </Card>
        <Card>
          <CardHeader title="Model health" icon={<Activity />} />
          <CardBody className="space-y-3 text-sm">
            <div className="flex items-center justify-between"><span>Sentiment</span>
              <Badge tone={sys.sentiment_model.is_fallback ? "warning" : "positive"}>{sys.sentiment_model.is_fallback ? "Lexicon fallback" : sys.sentiment_model.name}</Badge></div>
            <div className="flex items-center justify-between"><span>RL engine</span><Badge tone={sys.rl.available ? "positive" : "warning"}>{sys.rl.available ? "PPO/DQN available" : "unavailable"}</Badge></div>
            {d.models.map((m: any) => (
              <div key={m.version} className="flex items-center justify-between gap-2">
                <span className="truncate text-muted-foreground">{m.name} <span className="num text-[11px]">{m.version}</span></span>
                <StatusBadge status={m.active ? "approved" : m.lifecycle} />
              </div>
            ))}
            {sys.sentiment_model.is_fallback && <p className="text-[11px] text-muted-foreground">FinBERT is not loaded in this environment ({String(sys.sentiment_model.load_error ?? "").slice(0, 80)}…). Sentiment uses the labelled lexicon fallback.</p>}
          </CardBody>
        </Card>
        <Card>
          <CardHeader title="Alerts & audit" icon={<ShieldCheck />} actions={<Link to="/app/alerts"><Button size="sm" variant="ghost">Alerts</Button></Link>} />
          <CardBody className="space-y-2 text-sm">
            {d.alerts.length === 0 && <p className="text-muted-foreground">No triggered alerts.</p>}
            {d.alerts.map((a: any) => <p key={a.id} className="line-clamp-2"><Badge tone="warning">alert</Badge> {a.message}</p>)}
            <div className="border-t pt-2">
              {d.audit.map((a: any, i: number) => (
                <p key={i} className="flex justify-between gap-2 text-xs text-muted-foreground"><span className="num truncate">{a.action}</span><span>{ago(a.at)}</span></p>
              ))}
            </div>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
