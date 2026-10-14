import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Layers, Scale, Sigma } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { ago, date, fixed, pct } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/form";
import { Badge, EmptyState, LoadingBlock, Notice } from "@/components/ui/feedback";
import { KV } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";

const FEATURE_LABELS: Record<string, string> = {
  intercept: "b0 (intercept)", logit_text: "logit(text model Pr(credible))", v_plus: "V+ filing supports a claim",
  v_minus: "V- filing refutes a claim", logit_reputation: "logit(source reputation q)", liquidity: "liquidity (log traded value)",
  small_cap: "small / micro cap", reshare_burst: "re-share burst (cluster size)",
};

/** Eq. 11 stacked credibility model: active coefficients, evaluation and (for reviewers) training. */
export function StackerCard({ canTrain }: { canTrain: boolean }) {
  const q = useQuery({ queryKey: ["credibility", "stacker"], queryFn: () => api("/credibility/stacker") });
  const [data, setData] = useState<"demo" | "real">("demo");
  const train = useAction(() => api("/credibility/stacker/train", { method: "POST", body: { data, activate: true } }), {
    success: "Stacker trained and activated — run 'Reprocess news' to rescore articles", invalidate: [["credibility"]],
  });
  if (q.isLoading) return <Card><LoadingBlock rows={6} className="p-4" /></Card>;
  const a = q.data?.active;
  const latest = q.data?.versions?.find((v: any) => v.is_active) ?? q.data?.versions?.[0];
  const t = latest?.metrics?.test;
  return (
    <Card>
      <CardHeader title="Combined credibility c_k (Eq. 11)" icon={<Sigma />} description={q.data?.equation}
        actions={a && <Badge tone={a.trained ? (a.calibrated ? "positive" : "warning") : "neutral"}>{a.trained ? (a.calibrated ? "trained · isotonic-calibrated" : "trained") : "documented prior (not fitted)"}</Badge>} />
      <CardBody className="space-y-4">
        <div className="grid gap-4 lg:grid-cols-2">
          <div>
            <p className="mb-2 text-xs font-medium text-muted-foreground">Coefficients in use · {a?.name}:{a?.version}</p>
            <KV cols={1} items={Object.entries(a?.coefficients ?? {}).map(([k, v]) => [FEATURE_LABELS[k] ?? k,
              <span key={k} className={cn("num", (v as number) > 0 ? "text-positive" : (v as number) < 0 ? "text-negative" : "")}>{fixed(v as number, 3)}</span>]) as any} />
            <p className="mt-2 text-[11px] text-muted-foreground">Items with c_k below θ = {q.data?.theta} never move the sentiment signal (Eq. 1) but still lower c̄, which drives the exposure gate (Eq. 5). No supporting filing is neutral, never a penalty.</p>
          </div>
          <div>
            <p className="mb-2 text-xs font-medium text-muted-foreground">Held-out evaluation (latest 20% by time){latest?.synthetic ? " · SYNTHETIC labels" : ""}</p>
            {t ? (
              <KV cols={1} items={[
                ["Macro-F1", fixed(t.macro_f1, 3)], ["Recall (misleading)", fixed(t.recall_misleading, 3)],
                ["False-positive rate", fixed(t.false_positive_rate, 3)], ["PR-AUC (misleading)", fixed(t.pr_auc_misleading, 3)],
                ["ECE (10 bins)", fixed(t.ece, 3)], ["Median time to correct flag", latest.metrics.time_to_correct_flag?.median_minutes != null ? `${fixed(latest.metrics.time_to_correct_flag.median_minutes, 0)} min` : "—"],
                ["Test articles", t.n],
              ]} />
            ) : <p className="text-sm text-muted-foreground">No trained stacker yet. The documented prior coefficients are used until one is trained on labelled articles.</p>}
            {t?.fpr_by_market_cap_band && (
              <div className="mt-2 text-xs">
                <p className="mb-1 text-muted-foreground">False-positive rate by market-cap band (paper 4.6 fairness check)</p>
                <div className="flex flex-wrap gap-1.5">{Object.entries(t.fpr_by_market_cap_band).map(([band, v]: any) => (
                  <Badge key={band}>{band}: {v.false_positive_rate == null ? "—" : pct(v.false_positive_rate, 1)} (n={v.genuine})</Badge>))}</div>
              </div>
            )}
          </div>
        </div>
        {latest?.synthetic && <Notice tone="demo">Trained and evaluated on synthetic demo labels: this shows the mechanics only. The paper's target (macro-F1 ≥ 0.80 on the Indian Financial Misinformation set) needs real labelled claims.</Notice>}
        {canTrain && (
          <div className="flex flex-wrap items-center gap-2 border-t pt-3">
            <Select aria-label="Training labels" value={data} onChange={(e) => setData(e.target.value as "demo" | "real")} className="w-64">
              <option value="demo">Demo ground truth (synthetic)</option><option value="real">Accepted analyst labels (real articles)</option>
            </Select>
            <Button onClick={() => train.mutate()} loading={train.isPending}>Train & activate stacker</Button>
            <span className="text-[11px] text-muted-foreground">Time split 60 / 20 / 20: logistic fit, isotonic calibration, untouched test.</span>
          </div>
        )}
      </CardBody>
    </Card>
  );
}

/** Eq. 10 source reputation: Beta posterior of each publisher's genuine-item rate. */
export function SourcesCard() {
  const [demo, setDemo] = useState<"" | "true" | "false">("");
  const q = useQuery({ queryKey: ["credibility", "sources", demo], queryFn: () => api("/credibility/sources", { query: { demo: demo || undefined } }) });
  return (
    <Card>
      <CardHeader title="Source track records (Eq. 10)" icon={<Scale />}
        description="q = (α0 + genuine) / (α0 + β0 + genuine + false). New sources start at Beta(2,2) and have to earn trust; filing outcomes and accepted analyst labels update it."
        actions={<Select aria-label="Data" value={demo} onChange={(e) => setDemo(e.target.value as any)} className="w-36"><option value="">All</option><option value="false">Real</option><option value="true">Demo</option></Select>} />
      <DataTable dense loading={q.isLoading} rows={q.data} rowKey={(r: any) => r.publisher} maxHeight="360px"
        empty={<EmptyState title="No sources yet" />}
        columns={[
          { key: "p", header: "Publisher", cell: (r: any) => <span className="text-xs">{r.publisher}</span> },
          { key: "q", header: "Reputation q", align: "right", sortValue: (r: any) => r.q_hat, cell: (r: any) => (
            <span className="inline-flex items-center gap-2"><span className="h-1.5 w-16 overflow-hidden rounded-full bg-muted"><span className="block h-full bg-primary" style={{ width: `${r.q_hat * 100}%` }} /></span><span className="num text-xs">{fixed(r.q_hat, 2)}</span></span>) },
          { key: "g", header: "Genuine · false", align: "right", sortValue: (r: any) => r.genuine + r.false, cell: (r: any) => <span className="num text-xs">{r.genuine} · {r.false}</span> },
          { key: "pr", header: "Prior α0 · β0", align: "right", hideOnMobile: true, cell: (r: any) => <span className="num text-xs">{fixed(r.alpha0, 1)} · {fixed(r.beta0, 1)}</span> },
          { key: "n", header: "Articles", align: "right", hideOnMobile: true, sortValue: (r: any) => r.articles, cell: (r: any) => <span className="num text-xs">{r.articles}</span> },
          { key: "l", header: "Last outcome", hideOnMobile: true, cell: (r: any) => <span className="text-xs text-muted-foreground">{ago(r.last_outcome_at)}</span> },
        ]} />
      <p className="px-4 pb-3 text-[11px] text-muted-foreground">Scores are model inputs with stated uncertainty, not judgements about any publisher, and are not published outside this workspace (paper 4.6).</p>
    </Card>
  );
}

/** Paper 3.8 alerts view: bursts of low-credibility items about one stock. */
export function ClustersCard() {
  const [hours, setHours] = useState(48);
  const [minItems, setMinItems] = useState(3);
  const q = useQuery({ queryKey: ["credibility", "clusters", hours, minItems], queryFn: () => api("/credibility/clusters", { query: { hours, min_items: minItems } }),
    refetchInterval: 120_000 });
  const rows: any[] = q.data?.clusters ?? [];
  return (
    <Card>
      <CardHeader title="Misinformation clusters" icon={<AlertTriangle />}
        description="Several low-credibility items about the same stock in a short window — the early signature of a pump. Create a 'Misinformation cluster' alert to be notified."
        actions={<div className="flex items-center gap-2 text-xs">
          <span>window</span><Input aria-label="Window hours" type="number" min={1} max={2160} value={hours} onChange={(e) => setHours(Math.max(1, Number(e.target.value)))} className="h-8 w-20" /><span>h ·</span>
          <span>min</span><Input aria-label="Minimum items" type="number" min={2} max={50} value={minItems} onChange={(e) => setMinItems(Math.max(2, Number(e.target.value)))} className="h-8 w-16" /><span>items</span>
        </div>} />
      {q.isLoading ? <LoadingBlock rows={4} className="p-4" /> : rows.length === 0 ? (
        <EmptyState icon={<Layers />} title="No clusters in this window" description={`No stock has ${minItems}+ items below θ = ${q.data?.theta ?? 0.5} in the last ${hours} hours.`} />
      ) : (
        <ul className="divide-y">
          {rows.map((c) => (
            <li key={c.symbol_id} className="px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm"><span className="num font-semibold">{c.ticker}</span> <span className="text-muted-foreground">{c.name}</span></p>
                <span className="flex flex-wrap gap-1.5">
                  {c.pump_signature && <Badge tone="negative">pump signature: mostly positive tone</Badge>}
                  <Badge tone="warning">{c.low_credibility_items} of {c.total_items} items below θ</Badge>
                  <Badge>mean c {fixed(c.mean_credibility, 2)}</Badge>
                  {c.market_cap_bucket && <Badge>{c.market_cap_bucket} cap</Badge>}
                </span>
              </div>
              <p className="mt-1 text-[11px] text-muted-foreground">{c.distinct_publishers} publisher(s) · {date(c.first_seen, true)} → {date(c.last_seen, true)}</p>
              <ul className="mt-1.5 space-y-0.5">{c.items.map((it: any) => (
                <li key={it.article_id} className="truncate text-xs"><span className="num text-muted-foreground">c={fixed(it.credibility, 2)}</span> · {it.title} <span className="text-muted-foreground">({it.publisher})</span></li>))}</ul>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
