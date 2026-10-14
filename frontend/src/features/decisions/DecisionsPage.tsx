import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowRight, Bot, CheckCircle2, GitBranch, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { date, fixed, money, pct, titleCase } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox, Field, Select } from "@/components/ui/form";
import { Badge, CredibilityBadge, DemoBadge, EmptyState, ErrorState, EvidenceBadge, LoadingBlock, Notice } from "@/components/ui/feedback";
import { ConfirmDialog, Dialog } from "@/components/ui/overlay";
import { KV, PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { cn } from "@/lib/utils";

function WeightsTable({ d }: { d: any }) {
  const keys = Array.from(new Set([...Object.keys(d.previous_weights ?? {}), ...Object.keys(d.proposed_weights ?? {}), ...Object.keys(d.gated_weights ?? {}), ...Object.keys(d.executed_weights ?? {})]))
    .sort((a, b) => (a === "CASH" ? 1 : b === "CASH" ? -1 : (d.executed_weights[b] ?? 0) - (d.executed_weights[a] ?? 0)));
  const cell = (v?: number) => <span className="num">{v ? pct(v, 1) : "—"}</span>;
  return (
    <table className="w-full text-sm">
      <thead><tr className="border-b text-[11px] uppercase tracking-wide text-muted-foreground">
        <th className="py-1.5 text-left font-medium">Asset</th><th className="text-right font-medium">Previous</th><th className="text-right font-medium">Policy proposal</th><th className="text-right font-medium">After gate</th><th className="text-right font-medium">Executed</th></tr></thead>
      <tbody>{keys.map((k) => (
        <tr key={k} className="border-b border-border/50">
          <td className="py-1.5"><span className={cn("num", k === "CASH" && "text-muted-foreground")}>{k}</span></td>
          <td className="text-right">{cell(d.previous_weights[k])}</td><td className="text-right">{cell(d.proposed_weights[k])}</td>
          <td className="text-right">{cell(d.gated_weights?.[k])}</td><td className="text-right font-medium">{cell(d.executed_weights[k])}</td>
        </tr>))}
      </tbody>
    </table>
  );
}

function SensitivityBars({ values }: { values: Record<string, number> }) {
  const max = Math.max(0.0001, ...Object.values(values));
  return (
    <ul className="space-y-1.5">
      {Object.entries(values).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
        <li key={k} className="grid grid-cols-[150px_1fr_50px] items-center gap-2 text-xs">
          <span>{titleCase(k)}</span>
          <span className="h-2 rounded bg-muted"><span className="block h-2 rounded bg-accent" style={{ width: `${(v / max) * 100}%` }} /></span>
          <span className="num text-right">{v.toFixed(3)}</span>
        </li>
      ))}
    </ul>
  );
}

export function DecisionDetail({ id, onApplied }: { id: number; onApplied?: () => void }) {
  const nav = useNavigate();
  const q = useQuery({ queryKey: ["decisions", "detail", id], queryFn: () => api(`/decisions/${id}`) });
  const [confirm, setConfirm] = useState(false);
  const apply = useAction(() => api(`/decisions/${id}/apply`, { method: "POST", body: { confirm: true } }), {
    success: (r: any) => `${r.orders.filter((o: any) => o.status === "filled").length} simulated orders filled`, invalidate: [["portfolios"], ["portfolio"], ["overview"]],
    onSuccess: () => { setConfirm(false); onApplied?.(); },
  });
  if (q.isLoading) return <LoadingBlock rows={10} />;
  if (q.error) return <ErrorState error={q.error} />;
  const d = q.data;
  const ex = d.explanation ?? {};
  const g = d.gate ?? {};
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        {d.is_demo && <DemoBadge />}<Badge tone="primary">{d.strategy}</Badge><Badge>{d.model_version}</Badge>
        <span className="text-xs text-muted-foreground">{d.label}</span>
      </div>
      <p className="text-sm leading-relaxed">{d.rationale}</p>

      <div className="rounded-lg border p-4">
        <p className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground"><GitBranch className="size-4" /> Decision trace</p>
        <ol className="flex flex-wrap items-center gap-2 text-xs">
          {d.trace.map((t: string, i: number) => (
            <li key={t} className="flex items-center gap-2"><span className="rounded-md border bg-muted/40 px-2 py-1">{t}</span>{i < d.trace.length - 1 && <ArrowRight className="size-3 text-muted-foreground" />}</li>
          ))}
        </ol>
        <div className="mt-3"><KV items={[["Data cutoff", date(d.data_cutoff, true)], ["Execution", d.execution_date ? `${date(d.execution_date)} (next open)` : "on confirmation (paper portfolio)"],
          ["One-way turnover", pct(d.turnover, 1)], ["Estimated costs", money(d.estimated_costs, true)]]} /></div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-lg border p-4"><p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Allocations</p><WeightsTable d={d} /></div>
        <div className="space-y-4">
          <div className="rounded-lg border p-4">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Credibility exposure gate</p>
            {g.enabled === false || g.multiplier === undefined ? <p className="text-sm text-muted-foreground">Gate not applied for this strategy.</p> : (
              <KV cols={1} items={[["Aggregate credibility c̄", fixed(g.c_bar, 3)], ["Thresholds c_low / c_high", `${g.c_low} / ${g.c_high}`], ["Minimum multiplier g_min", g.g_min],
                ["Exposure multiplier g", <b key="g">{fixed(g.multiplier, 3)}</b>], ["Moved to cash", pct(g.shifted_to_cash, 1)]]} />
            )}
          </div>
          <div className="rounded-lg border p-4">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Risk constraints applied</p>
            {d.constraints_applied.length === 0 ? <p className="text-sm text-muted-foreground">None — proposal was already feasible.</p> : (
              <ul className="space-y-1 text-xs">{d.constraints_applied.map((c: any, i: number) => <li key={i}><Badge tone="warning">{c.constraint}</Badge> {c.asset ?? ""} {fixed(c.from, 3)} → {fixed(c.to, 3)}</li>)}</ul>
            )}
          </div>
        </div>
      </div>

      <div className="rounded-lg border p-4">
        <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Model explanation</p>
        {ex.rule && <p className="mb-2 text-sm">{ex.rule}</p>}
        {ex.components && (
          <DataTable dense rows={ex.components} rowKey={(r: any) => r.ticker} columns={[
            { key: "t", header: "Asset", cell: (r: any) => <span className="num">{r.ticker}</span> },
            { key: "m", header: "Momentum z", align: "right", sortValue: (r: any) => r.momentum_z, cell: (r: any) => <span className="num">{fixed(r.momentum_z)}</span> },
            { key: "s", header: "Sentiment S", align: "right", cell: (r: any) => <span className="num">{fixed(r.sentiment, 3)}</span> },
            { key: "sc", header: "Score", align: "right", sortValue: (r: any) => r.score, cell: (r: any) => <span className="num">{fixed(r.score)}</span> },
            { key: "x", header: "Selected", align: "center", cell: (r: any) => (r.selected ? <CheckCircle2 className="mx-auto size-4 text-positive" /> : "") },
          ]} />
        )}
        {ex.policy && <p className="text-sm">{ex.policy}{ex.action ? ` → action ${ex.action}` : ""}</p>}
        {ex.diagnostics?.q_values && (
          <div className="mt-2 grid grid-cols-2 gap-1 text-xs sm:grid-cols-4">{ex.diagnostics.q_values.map((qv: number, i: number) => (
            <span key={i} className={cn("rounded border px-2 py-1", ex.action_labels?.[i] === ex.action && "border-primary bg-primary/10")}>{ex.action_labels?.[i]}: <span className="num">{qv.toFixed(4)}</span></span>))}</div>
        )}
        {ex.diagnostics?.state_value !== undefined && <p className="mt-1 text-xs text-muted-foreground">Critic state value: {ex.diagnostics.state_value}</p>}
        {ex.perturbation_sensitivity && (
          <div className="mt-3"><p className="mb-2 text-xs text-muted-foreground">{ex.perturbation_sensitivity.method}</p><SensitivityBars values={ex.perturbation_sensitivity.values} /></div>
        )}
        {ex.shap_groups && (
          <div className="mt-3">
            <p className="mb-2 text-xs text-muted-foreground">Shapley attribution over the policy's input groups (paper Section 3.8): how much each group moved the proposed weights, in total weight changed.</p>
            <SensitivityBars values={ex.shap_groups.group_importance} />
            {Object.keys(ex.shap_groups.per_asset ?? {}).length > 0 && (
              <DataTable dense rows={Object.entries(ex.shap_groups.per_asset)} rowKey={(r: any) => r[0]} columns={[
                { key: "t", header: "Asset", cell: (r: any) => <span className="num text-xs">{r[0]}</span> },
                ...["price_features", "sentiment", "credibility", "previous_weights"].map((g) => ({
                  key: g, header: g.replace("_", " "), align: "right" as const,
                  cell: (r: any) => <span className={cn("num text-xs", r[1][g] > 0 ? "text-positive" : r[1][g] < 0 ? "text-negative" : "")}>{r[1][g] > 0 ? "+" : ""}{(r[1][g] * 100).toFixed(1)}%</span>,
                })),
              ]} />
            )}
            <p className="mt-1 text-[11px] text-muted-foreground">{ex.shap_groups.method}. Absent groups are set to neutral values (training mean, no sentiment, no-news credibility, all-cash).</p>
          </div>
        )}
        <p className="mt-3 text-[11px] text-muted-foreground">Explanations describe how the policy responded to its inputs; they are not causal claims.</p>
      </div>

      <div className="rounded-lg border p-4">
        <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Evidence used (as known at the decision cutoff)</p>
        {d.evidence_articles.length === 0 ? <p className="text-sm text-muted-foreground">No eligible news for the held assets in the aggregation window.</p> : (
          <ul className="divide-y">{d.evidence_articles.map((a: any) => (
            <li key={a.id} className="py-2">
              <button type="button" className="text-left text-sm hover:text-primary" onClick={() => nav(`/app/news?article=${a.id}`)}>{a.title}</button>
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                <span className="num">{a.tickers.join(", ")}</span> · first seen {date(a.first_seen_at, true)} · status then: <CredibilityBadge status={a.status_at_decision} /><EvidenceBadge status={a.evidence_status_at_decision} />
              </div>
            </li>))}</ul>
        )}
        {Object.keys(d.sentiment?.explanations ?? {}).length > 0 && (
          <div className="mt-3 space-y-2">{Object.entries(d.sentiment.explanations).map(([tk, e]: [string, any]) => (
            <p key={tk} className="text-xs text-muted-foreground"><span className="num font-medium text-foreground">{tk}</span>: S = {fixed(e.signal, 3)}, c̄ = {fixed(e.credibility_confidence, 3)} from {e.n_articles} article(s)</p>))}</div>
        )}
      </div>

      {d.portfolio_id && (
        <>
          <Notice tone="warning" title="Apply to paper portfolio?">Applying creates simulated orders to move the paper portfolio toward the executed weights. No real orders are placed.</Notice>
          <Button onClick={() => setConfirm(true)}>Apply to paper portfolio</Button>
          <ConfirmDialog open={confirm} onOpenChange={setConfirm} title="Apply this decision?" confirmLabel="Place simulated orders"
            description="Orders are simulated at the latest available close with modelled charges." onConfirm={() => apply.mutate()} loading={apply.isPending} />
        </>
      )}
    </div>
  );
}

export default function DecisionsPage() {
  const [sp, setSp] = useSearchParams();
  const [page, setPage] = useState(1);
  const [strategy, setStrategy] = useState("");
  const [gatedOnly, setGatedOnly] = useState(false);
  const [source, setSource] = useState<string>("");
  const [genPid, setGenPid] = useState<number | "">("");
  const [genModel, setGenModel] = useState<number | "">("");
  const id = Number(sp.get("id")) || null;
  const backtests = useQuery({ queryKey: ["backtests", "list-all"], queryFn: () => api("/backtests", { query: { page_size: 100 } }) });
  const portfolios = useQuery({ queryKey: ["portfolios"], queryFn: () => api("/portfolios") });
  const models = useQuery({ queryKey: ["models", "rl"], queryFn: () => api("/rl/models") });
  const query: any = { page, page_size: 20, strategy, gated_only: gatedOnly };
  if (source.startsWith("bt:")) query.backtest_id = source.slice(3);
  if (source.startsWith("pf:")) query.portfolio_id = source.slice(3);
  const list = useQuery({ queryKey: ["decisions", query], queryFn: () => api("/decisions", { query }), placeholderData: keepPreviousData });
  const gen = useAction(() => api("/decisions/generate", { method: "POST", body: { portfolio_id: genPid, model_version_id: genModel || null } }), {
    success: "Recommendation generated (simulated research output)", invalidate: [["decisions"]], onSuccess: (r: any) => setSp({ id: String(r.id) }),
  });
  const approvedRl = (models.data ?? []).filter((m: any) => m.family.startsWith("rl_") && m.lifecycle === "approved");

  return (
    <div className="space-y-4">
      <PageHeader title="AI Decisions" description="Every simulated decision with its full rationale: data cutoff, policy proposal, credibility gate, constraints, costs and evidence." />
      <div className="grid gap-4 xl:grid-cols-[340px_1fr]">
        <Card>
          <CardHeader title="Generate a recommendation" icon={<Sparkles />} description="Uses the latest available data for your paper portfolio" />
          <CardBody className="space-y-3">
            <Field label="Paper portfolio" htmlFor="gp">
              <Select id="gp" value={genPid} onChange={(e) => setGenPid(e.target.value ? Number(e.target.value) : "")}>
                <option value="">Select…</option>{portfolios.data?.map((p: any) => <option key={p.id} value={p.id}>{p.name} ({p.data_mode})</option>)}
              </Select>
            </Field>
            <Field label="Policy" htmlFor="gm" hint={approvedRl.length === 0 ? "Approve a trained RL model in Model Training to use it here." : undefined}>
              <Select id="gm" value={genModel} onChange={(e) => setGenModel(e.target.value ? Number(e.target.value) : "")}>
                <option value="">Rule-based (momentum + credibility-weighted sentiment)</option>
                {approvedRl.map((m: any) => <option key={m.id} value={m.id}>{m.name} · {m.version}</option>)}
              </Select>
            </Field>
            <Button className="w-full" onClick={() => gen.mutate()} loading={gen.isPending} disabled={!genPid}><Bot /> Generate</Button>
            <p className="text-[11px] text-muted-foreground">Research output for simulation only — not personalised investment advice.</p>
          </CardBody>
        </Card>
        <Card>
          <CardHeader title="Decision log" actions={<>
            <Select aria-label="Source" value={source} onChange={(e) => { setSource(e.target.value); setPage(1); }} className="w-56">
              <option value="">All sources</option>
              {portfolios.data?.map((p: any) => <option key={`pf${p.id}`} value={`pf:${p.id}`}>Portfolio: {p.name}</option>)}
              {backtests.data?.items?.map((b: any) => <option key={`bt${b.id}`} value={`bt:${b.id}`}>Backtest #{b.id}: {b.name}</option>)}
            </Select>
            <Select aria-label="Strategy" value={strategy} onChange={(e) => { setStrategy(e.target.value); setPage(1); }} className="w-44">
              <option value="">All strategies</option>{["rule_based", "ppo_credibility", "ppo_no_gate", "ppo_unfiltered", "dqn_credibility"].map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
            <Checkbox id="go" label="Gate active" checked={gatedOnly} onChange={setGatedOnly} />
          </>} />
          {list.error ? <ErrorState error={list.error} /> : (
            <DataTable loading={list.isLoading} rows={list.data?.items} rowKey={(r: any) => r.id} onRowClick={(r: any) => setSp({ id: String(r.id) })} selectedKey={id}
              page={list.data ? { page, pages: list.data.pages, total: list.data.total, onPage: setPage } : undefined}
              empty={<EmptyState icon={<Bot />} title="No decisions" description="Run a backtest with rule-based or RL strategies, or generate a recommendation." />}
              columns={[
                { key: "d", header: "Cutoff", cell: (r: any) => <span className="text-xs">{date(r.data_cutoff, true)}</span> },
                { key: "s", header: "Strategy", cell: (r: any) => <div><p className="text-sm">{r.strategy}</p><p className="num text-[10px] text-muted-foreground">{r.model_version}</p></div> },
                { key: "src", header: "Source", hideOnMobile: true, cell: (r: any) => <Badge>{r.backtest_id ? `backtest #${r.backtest_id}` : `portfolio #${r.portfolio_id}`}</Badge> },
                { key: "g", header: "Gate g", align: "right", cell: (r: any) => r.gate?.multiplier === undefined ? "—" : <Badge tone={r.gate.multiplier < 1 ? "warning" : "neutral"}>{Number(r.gate.multiplier).toFixed(2)}</Badge> },
                { key: "e", header: "Equity", align: "right", cell: (r: any) => <span className="num">{pct(1 - (r.executed_weights.CASH ?? 0), 0)}</span> },
                { key: "t", header: "Turnover", align: "right", hideOnMobile: true, cell: (r: any) => <span className="num">{pct(r.turnover, 1)}</span> },
              ]} />
          )}
        </Card>
      </div>
      <Dialog side open={!!id} onOpenChange={(o) => !o && setSp({})} title="Decision explanation" description="Traceable from market data and evidence to execution">
        {id && <DecisionDetail id={id} onApplied={() => setSp({})} />}
      </Dialog>
    </div>
  );
}
