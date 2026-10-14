import { useQuery } from "@tanstack/react-query";
import { Sigma } from "lucide-react";
import { api } from "@/lib/api";
import { fixed } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Badge, ErrorState, LoadingBlock, Notice } from "@/components/ui/feedback";
import { KV } from "@/components/ui/page";
import { LineSeriesChart } from "@/components/charts";

const COLORS = ["#8b93a7", "#eb6834", "#2a78d6", "#1baf7a", "#6250d6"];

/** Paper Section 4 reproduced live: Table 11 (costs), Proposition 1, Table 12 / Fig. 6 (gating simulation). */
export function PaperSection4() {
  const q = useQuery({ queryKey: ["research", "paper-analysis"], queryFn: () => api("/research/paper-analysis"), staleTime: Infinity });
  if (q.isLoading) return <Card><LoadingBlock rows={6} className="p-4" /></Card>;
  if (q.error) return <ErrorState error={q.error} />;
  const d = q.data;
  const names = Object.keys(d.gating.net_sharpe);
  const fig6 = d.gating.f_values.map((f: number) => Object.fromEntries([["f", f.toFixed(2)],
    ...names.map((n) => [n, d.gating.net_sharpe[n][f.toFixed(2)]?.mean ?? null])]));
  const table12Fs = ["0.00", "0.10", "0.20", "0.30"];
  const p1 = d.proposition_1;
  return (
    <Card>
      <CardHeader title="Paper Section 4: costs and the value of filtering" icon={<Sigma />}
        description="Reproduced from code on every load, with a fixed seed. Table 11 is exact arithmetic; the rest is a stylised Monte-Carlo simulation, not a market result."
        actions={<Badge tone="warning">simulation</Badge>} />
      <CardBody className="space-y-5">
        <div className="grid gap-5 lg:grid-cols-2">
          <div>
            <p className="mb-2 text-xs font-medium text-muted-foreground">Table 11 · statutory charges on a ₹{d.cost_table.notional.toLocaleString("en-IN")} round trip ({d.cost_table.schedule_version})</p>
            <table className="w-full text-xs">
              <thead><tr className="text-muted-foreground"><th className="text-left font-normal">Charge</th><th className="text-right font-normal">Buy ₹</th><th className="text-right font-normal">Sell ₹</th></tr></thead>
              <tbody>
                {d.cost_table.rows.map((r: any) => <tr key={r.charge} className="border-t"><td className="py-1">{r.charge}</td><td className="num text-right">{fixed(r.buy, 2)}</td><td className="num text-right">{fixed(r.sell, 2)}</td></tr>)}
                <tr className="border-t font-medium"><td className="py-1">Total</td><td className="num text-right">{fixed(d.cost_table.buy_total, 2)}</td><td className="num text-right">{fixed(d.cost_table.sell_total, 2)}</td></tr>
              </tbody>
            </table>
            <p className="mt-2 text-xs">Round trip <span className="num font-semibold">₹{fixed(d.cost_table.round_trip, 2)}</span> = <span className="num font-semibold">{fixed(d.cost_table.round_trip_pct, 4)}%</span> of notional, before spread and impact.</p>
          </div>
          <div>
            <p className="mb-2 text-xs font-medium text-muted-foreground">Proposition 1 · information-coefficient ratio when a fraction f of news is fake</p>
            <KV cols={1} items={[
              ...Object.entries(p1.ic_ratio_by_f).map(([f, v]) => [`f = ${f}`, <span key={f} className="num">{fixed(v as number, 3)}</span>]),
              ["Example: f = 0.20, recall 0.90, FPR 0.05", <span key="ex" className="num">{fixed(p1.example.ic_ratio_unfiltered, 3)} → {fixed(p1.example.ic_ratio_filtered, 3)} (f′ = {fixed(p1.example.f_prime, 4)})</span>],
            ] as any} />
          </div>
        </div>
        <div>
          <p className="mb-2 text-xs font-medium text-muted-foreground">Fig. 6 · mean net Sharpe vs fake-news fraction f ({d.gating.config.paths} paths × {d.gating.config.days} days)</p>
          <LineSeriesChart height={260} data={fig6} xKey="f" format={(v) => v.toFixed(2)} zeroLine
            series={names.map((n, i) => ({ key: n, label: n, color: COLORS[i % COLORS.length] }))} />
        </div>
        <div>
          <p className="mb-2 text-xs font-medium text-muted-foreground">Table 12 · net Sharpe (± 95% CI half-width)</p>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead><tr className="text-muted-foreground"><th className="text-left font-normal">Filter</th>{table12Fs.map((f) => <th key={f} className="text-right font-normal">f = {f}</th>)}</tr></thead>
              <tbody>{names.map((n) => (
                <tr key={n} className="border-t"><td className="py-1">{n}</td>{table12Fs.map((f) => {
                  const c = d.gating.net_sharpe[n][f];
                  return <td key={f} className="num text-right">{c ? `${fixed(c.mean, 2)} ± ${fixed(c.ci95_half_width, 2)}` : "—"}</td>;
                })}</tr>))}</tbody>
            </table>
          </div>
        </div>
        <Notice tone="demo">{d.gating.note ?? d.label}</Notice>
      </CardBody>
    </Card>
  );
}
