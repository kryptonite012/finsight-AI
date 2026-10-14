import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { Plus, RotateCcw, ShoppingCart, Trash2, Wallet } from "lucide-react";
import { api } from "@/lib/api";
import { useAction, usePreferences } from "@/lib/hooks";
import { useTheme } from "@/lib/theme";
import { date, money, number, pct, toneOf } from "@/lib/format";
import { paletteAt } from "@/lib/utils";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/form";
import { Badge, DemoBadge, EmptyState, ErrorState, LoadingBlock, Notice, StatusBadge } from "@/components/ui/feedback";
import { ConfirmDialog, Dialog, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { KV, PageHeader, Stat } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { LineSeriesChart } from "@/components/charts";

const createSchema = z.object({
  name: z.string().min(1, "Required").max(120),
  initial_capital: z.coerce.number().min(10000, "At least ₹10,000").max(1e11),
  data_mode: z.enum(["demo", "real"]),
  cost_schedule: z.string().min(1),
  max_position_weight: z.coerce.number().gt(0).max(1),
  cash_reserve: z.coerce.number().min(0).lt(1),
});

function CreateDialog({ open, onOpenChange, onCreated }: { open: boolean; onOpenChange: (o: boolean) => void; onCreated: (id: number) => void }) {
  const prefs = usePreferences();
  const sched = useQuery({ queryKey: ["cost-schedules"], queryFn: () => api("/portfolios/cost-schedules") });
  const form = useForm<z.infer<typeof createSchema>>({ resolver: zodResolver(createSchema),
    values: { name: "", initial_capital: prefs.data?.default_capital ?? 1_000_000, data_mode: (prefs.data?.default_market ?? "demo") as any,
      cost_schedule: prefs.data?.cost_schedule ?? "in_equity_delivery", max_position_weight: prefs.data?.max_position_weight ?? 0.25, cash_reserve: prefs.data?.cash_reserve ?? 0 } });
  const create = useAction((v: z.infer<typeof createSchema>) => api("/portfolios", { method: "POST", body: v }), {
    success: "Paper portfolio created", invalidate: [["portfolios"]], onSuccess: (r: any) => { onCreated(r.id); onOpenChange(false); form.reset(); },
  });
  const e = form.formState.errors;
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Create paper portfolio" description="Virtual capital only. Orders are simulated and never sent to a broker."
      footer={<Button onClick={form.handleSubmit((v) => create.mutate(v))} loading={create.isPending}>Create</Button>}>
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={(ev) => ev.preventDefault()}>
        <Field label="Name" htmlFor="pn" error={e.name?.message} className="sm:col-span-2"><Input id="pn" {...form.register("name")} /></Field>
        <Field label="Initial capital (₹)" htmlFor="pc" error={e.initial_capital?.message}><Input id="pc" type="number" {...form.register("initial_capital")} /></Field>
        <Field label="Data mode" htmlFor="pm"><Select id="pm" {...form.register("data_mode")}><option value="demo">Demo (synthetic)</option><option value="real">Real (imported EOD data)</option></Select></Field>
        <Field label="Cost schedule" htmlFor="ps" className="sm:col-span-2"><Select id="ps" {...form.register("cost_schedule")}>{sched.data?.map((s: any) => <option key={s.name} value={s.name}>{s.name} — {s.description}</option>)}</Select></Field>
        <Field label="Max position weight" htmlFor="pw" error={e.max_position_weight?.message}><Input id="pw" type="number" step="0.05" {...form.register("max_position_weight")} /></Field>
        <Field label="Cash reserve" htmlFor="pr" error={e.cash_reserve?.message}><Input id="pr" type="number" step="0.05" {...form.register("cash_reserve")} /></Field>
      </form>
    </Dialog>
  );
}

function OrderTicket({ pid, mode, holdings }: { pid: number; mode: string; holdings: any[] }) {
  const syms = useQuery({ queryKey: ["market", "symbols", mode], queryFn: () => api("/market/symbols", { query: { mode, asset_type: "equity", page_size: 200, with_data: true } }) });
  const [sid, setSid] = useState<number | null>(null);
  const [side, setSide] = useState<"BUY" | "SELL">("BUY");
  const [qty, setQty] = useState(10);
  useEffect(() => { if (!sid && syms.data?.items?.length) setSid(syms.data.items[0].id); }, [syms.data, sid]);
  const preview = useQuery({ queryKey: ["cost-preview", pid, sid, side, qty], enabled: !!sid && qty > 0,
    queryFn: () => api(`/portfolios/${pid}/cost-preview`, { query: { symbol_id: sid, side, quantity: qty } }) });
  const place = useAction(() => api(`/portfolios/${pid}/orders`, { method: "POST", body: { symbol_id: sid, side, quantity: qty } }), {
    success: (r: any) => (r.status === "filled" ? `Simulated ${r.side} ${r.quantity} ${r.ticker} filled` : `Order rejected: ${r.reject_reason}`),
    invalidate: [["portfolios"], ["portfolio"], ["overview"]],
  });
  const held = holdings.find((h) => h.symbol_id === sid);
  const ch = preview.data?.charges;
  return (
    <Card>
      <CardHeader title="Simulated order ticket" icon={<ShoppingCart />} description="Market order at the latest available close + slippage" />
      <CardBody className="space-y-3">
        <Field label="Symbol" htmlFor="os"><Select id="os" value={sid ?? ""} onChange={(e) => setSid(Number(e.target.value))}>
          {syms.data?.items?.map((s: any) => <option key={s.id} value={s.id}>{s.ticker} — {s.name}</option>)}</Select></Field>
        <div className="grid grid-cols-2 gap-2">
          {(["BUY", "SELL"] as const).map((s) => (
            <Button key={s} type="button" variant={side === s ? (s === "BUY" ? "default" : "destructive") : "secondary"} onClick={() => setSide(s)} aria-pressed={side === s}>{s}</Button>
          ))}
        </div>
        <Field label={`Quantity (shares)${held ? ` · holding ${held.quantity}` : ""}`} htmlFor="oq"><Input id="oq" type="number" min={1} value={qty} onChange={(e) => setQty(Math.max(0, Math.floor(Number(e.target.value))))} /></Field>
        {preview.data && (
          <div className="rounded-md bg-muted/40 p-3 text-xs">
            <KV cols={1} items={[
              ["Reference price", `${money(preview.data.reference_price, true)} (${date(preview.data.price_date)})`],
              ["Execution price", money(preview.data.execution_price, true)],
              ["Gross value", money(preview.data.gross_value, true)],
              ["STT · stamp", `${money(ch.stt, true)} · ${money(ch.stamp_duty, true)}`],
              ["Exchange · SEBI · GST", `${money(ch.exchange_txn, true)} · ${money(ch.sebi_fee, true)} · ${money(ch.gst, true)}`],
              ["Total charges", <b key="t">{money(ch.total, true)}</b>],
              ["Schedule", ch.schedule_version],
            ]} />
            <p className="mt-2 text-muted-foreground">{preview.data.price_basis}</p>
          </div>
        )}
        <Button className="w-full" onClick={() => place.mutate()} loading={place.isPending} disabled={!sid || qty <= 0}>Place simulated {side.toLowerCase()} order</Button>
        <p className="text-[11px] text-muted-foreground">Long-only, no leverage, whole shares. Orders breaching cash, position limits or holdings are rejected and logged.</p>
      </CardBody>
    </Card>
  );
}

export default function PortfolioSimulator() {
  const [sp, setSp] = useSearchParams();
  const { resolved } = useTheme();
  const list = useQuery({ queryKey: ["portfolios"], queryFn: () => api("/portfolios") });
  const [creating, setCreating] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [orderPage, setOrderPage] = useState(1);
  const [orderStatus, setOrderStatus] = useState("");
  const pid = Number(sp.get("id")) || list.data?.[0]?.id;
  const p = list.data?.find((x: any) => x.id === pid);
  const history = useQuery({ queryKey: ["portfolio", pid, "history"], queryFn: () => api(`/portfolios/${pid}/history`), enabled: !!pid });
  const orders = useQuery({ queryKey: ["portfolio", pid, "orders", orderPage, orderStatus], enabled: !!pid,
    queryFn: () => api(`/portfolios/${pid}/orders`, { query: { page: orderPage, page_size: 15, status: orderStatus } }) });
  const reset = useAction(() => api(`/portfolios/${pid}/reset`, { method: "POST", body: { confirm: "RESET" } }), {
    success: "Portfolio reset to initial capital", invalidate: [["portfolios"], ["portfolio"]], onSuccess: () => setResetting(false),
  });
  const del = useAction(() => api(`/portfolios/${pid}`, { method: "DELETE" }), {
    success: "Portfolio deleted", invalidate: [["portfolios"]], onSuccess: () => { setDeleting(false); setSp({}); },
  });
  const v = p?.valuation;
  const pie = useMemo(() => (v ? [...v.holdings.map((h: any) => ({ name: h.ticker, value: h.market_value ?? 0 })), { name: "CASH", value: v.cash }] : []), [v]);
  const equity = useMemo(() => {
    const vals = history.data?.valuations ?? [];
    return vals.map((x: any) => ({ date: x.at.slice(0, 16).replace("T", " "), total: x.total_value }));
  }, [history.data]);

  if (list.isLoading) return <LoadingBlock rows={10} />;
  if (list.error) return <ErrorState error={list.error} onRetry={() => list.refetch()} />;
  return (
    <div className="space-y-4">
      <PageHeader title="Portfolio Simulator" description="Paper trading with itemised Indian transaction costs. Every state change is persisted; nothing is sent to a broker."
        badges={p?.data_mode === "demo" ? <DemoBadge /> : p ? <Badge tone="info">real EOD data</Badge> : undefined}
        actions={<>
          {list.data?.length > 0 && <Select aria-label="Portfolio" value={pid ?? ""} onChange={(e) => setSp({ id: e.target.value })} className="w-60">
            {list.data.map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select>}
          <Button onClick={() => setCreating(true)}><Plus /> New portfolio</Button>
          {p && <Button variant="secondary" onClick={() => setResetting(true)}><RotateCcw /> Reset</Button>}
          {p && <Button variant="ghost" className="text-negative" aria-label="Delete portfolio" onClick={() => setDeleting(true)}><Trash2 /></Button>}
        </>} />
      {!p ? (
        <Card><EmptyState icon={<Wallet />} title="No paper portfolios yet" description="Start with virtual capital and practise with simulated orders." action={<Button onClick={() => setCreating(true)}>Create portfolio</Button>} /></Card>
      ) : (
        <>
          <Notice tone="info">{p.label}. Fills use the latest stored daily close plus 5 bps slippage — {p.data_mode === "demo" ? "synthetic demo prices" : "delayed end-of-day data"}, not live quotes.</Notice>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            <Stat label="Total value" value={money(v.total_value)} sub={`Initial ${money(p.initial_capital)}`} />
            <Stat label="Return" value={pct(v.total_return, 2, true)} tone={toneOf(v.total_return)} sub={`Realised ${money(v.realized_pnl)} · unrealised ${money(v.unrealized_pnl)}`} />
            <Stat label="Available cash" value={money(v.cash)} sub={`${pct(v.cash_weight, 1)} of value`} />
            <Stat label="Exposure" value={pct(v.exposure, 1)} sub={`Max position ${pct(p.max_position_weight, 0)} · reserve ${pct(p.cash_reserve, 0)}`} />
            <Stat label="Charges paid" value={money(v.total_costs, true)} sub={p.cost_schedule} />
          </div>
          <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
            <div className="space-y-4">
              <Tabs defaultValue="holdings">
                <TabsList><TabsTrigger value="holdings">Holdings</TabsTrigger><TabsTrigger value="orders">Orders & trades</TabsTrigger><TabsTrigger value="performance">Performance</TabsTrigger><TabsTrigger value="costs">Cost breakdown</TabsTrigger></TabsList>
                <TabsContent value="holdings">
                  <div className="grid gap-4 lg:grid-cols-[1fr_280px]">
                    <Card>
                      <DataTable rows={v.holdings} rowKey={(r: any) => r.symbol_id} empty={<EmptyState title="No holdings" description="Place a simulated order or apply an AI decision." />}
                        columns={[
                          { key: "t", header: "Symbol", sortValue: (r: any) => r.ticker, cell: (r: any) => <div><p className="num font-semibold">{r.ticker}</p><p className="text-[11px] text-muted-foreground">{r.name}</p></div> },
                          { key: "q", header: "Qty", align: "right", sortValue: (r: any) => r.quantity, cell: (r: any) => <span className="num">{number(r.quantity)}</span> },
                          { key: "a", header: "Avg cost", align: "right", cell: (r: any) => <span className="num">{money(r.avg_cost, true)}</span> },
                          { key: "p", header: "Price", align: "right", cell: (r: any) => <span className="num">{money(r.price, true)}</span> },
                          { key: "m", header: "Value", align: "right", sortValue: (r: any) => r.market_value, cell: (r: any) => <span className="num">{money(r.market_value)}</span> },
                          { key: "u", header: "Unrealised", align: "right", sortValue: (r: any) => r.unrealized_pnl, cell: (r: any) => <span className={`num ${toneOf(r.unrealized_pnl) === "positive" ? "text-positive" : toneOf(r.unrealized_pnl) === "negative" ? "text-negative" : ""}`}>{money(r.unrealized_pnl)}</span> },
                          { key: "w", header: "Weight", align: "right", sortValue: (r: any) => r.weight, cell: (r: any) => <span className="num">{pct(r.weight, 1)}</span> },
                        ]} />
                    </Card>
                    <Card>
                      <CardHeader title="Allocation" />
                      <CardBody>
                        <ResponsiveContainer width="100%" height={200}>
                          <PieChart>
                            <Pie data={pie} dataKey="value" nameKey="name" innerRadius={55} outerRadius={85} paddingAngle={2} stroke="none" isAnimationActive={false}>
                              {pie.map((d, i) => <Cell key={d.name} fill={d.name === "CASH" ? (resolved === "dark" ? "#4b5568" : "#cbd5e1") : paletteAt(i, resolved)} />)}
                            </Pie>
                            <Tooltip formatter={(x: number) => money(x)} />
                          </PieChart>
                        </ResponsiveContainer>
                        <ul className="mt-2 space-y-1 text-xs">
                          {pie.map((d, i) => <li key={d.name} className="flex justify-between"><span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: d.name === "CASH" ? "#8b93a7" : paletteAt(i, resolved) }} />{d.name}</span><span className="num">{pct(d.value / v.total_value, 1)}</span></li>)}
                        </ul>
                      </CardBody>
                    </Card>
                  </div>
                </TabsContent>
                <TabsContent value="orders">
                  <Card>
                    <CardHeader title="Simulated order history" actions={<Select aria-label="Status" value={orderStatus} onChange={(e) => { setOrderStatus(e.target.value); setOrderPage(1); }} className="w-36"><option value="">All</option><option value="filled">Filled</option><option value="rejected">Rejected</option></Select>} />
                    <DataTable loading={orders.isLoading} rows={orders.data?.items} rowKey={(r: any) => r.id}
                      page={orders.data ? { page: orderPage, pages: orders.data.pages, total: orders.data.total, onPage: setOrderPage } : undefined}
                      columns={[
                        { key: "d", header: "Time", cell: (r: any) => <span className="text-xs">{date(r.decision_at, true)}</span> },
                        { key: "s", header: "Order", cell: (r: any) => <span className="num text-sm"><Badge tone={r.side === "BUY" ? "info" : "warning"}>{r.side}</Badge> {r.quantity} {r.ticker}</span> },
                        { key: "st", header: "Status", cell: (r: any) => <div><StatusBadge status={r.status} />{r.reject_reason && <p className="mt-1 max-w-xs text-[11px] text-negative">{r.reject_reason}</p>}</div> },
                        { key: "p", header: "Fill", align: "right", cell: (r: any) => r.trade ? <span className="num text-xs">{money(r.trade.price, true)}</span> : "—" },
                        { key: "c", header: "Charges", align: "right", cell: (r: any) => r.trade ? <span className="num text-xs" title={JSON.stringify(r.trade.charges)}>{money(r.trade.total_charges, true)}</span> : "—" },
                        { key: "cf", header: "Cash flow", align: "right", cell: (r: any) => r.trade ? <span className="num text-xs">{money(r.trade.net_cash_flow, true)}</span> : "—" },
                        { key: "src", header: "Source", hideOnMobile: true, cell: (r: any) => <Badge>{r.source}</Badge> },
                      ]} />
                  </Card>
                </TabsContent>
                <TabsContent value="performance">
                  <div className="grid gap-4 lg:grid-cols-2">
                    <Card><CardHeader title="Recorded portfolio value" description="Snapshot at every state change (orders, resets)" />
                      <CardBody><LineSeriesChart data={equity} xKey="date" format={(x) => `₹${(x / 1e5).toFixed(1)}L`} series={[{ key: "total", label: "Portfolio value", color: "#3987e5" }]} /></CardBody></Card>
                    <Card><CardHeader title="Hypothetical back-valuation" description={history.data?.hypothetical_backvalued.label} />
                      <CardBody>{(history.data?.hypothetical_backvalued.series ?? []).length ? (
                        <LineSeriesChart data={history.data.hypothetical_backvalued.series} format={(x) => `₹${(x / 1e5).toFixed(1)}L`} series={[{ key: "value", label: "Back-valued (hypothetical)", color: "#9085e9", dashed: true }]} />
                      ) : <EmptyState title="No holdings to back-value" />}</CardBody></Card>
                  </div>
                </TabsContent>
                <TabsContent value="costs">
                  <Card><CardBody>
                    {history.data && Object.keys(history.data.cost_breakdown).length ? (
                      <KV items={Object.entries(history.data.cost_breakdown).map(([k, val]) => [k.replace("_", " "), money(val as number, true)]) as any} />
                    ) : <EmptyState title="No charges yet" />}
                    <p className="mt-3 text-[11px] text-muted-foreground">Charges follow the versioned schedule selected for this portfolio (configs/trading_costs.yaml). Verify statutory rates against current circulars.</p>
                  </CardBody></Card>
                </TabsContent>
              </Tabs>
            </div>
            <OrderTicket pid={p.id} mode={p.data_mode} holdings={v.holdings} />
          </div>
        </>
      )}
      <CreateDialog open={creating} onOpenChange={setCreating} onCreated={(id) => setSp({ id: String(id) })} />
      <ConfirmDialog open={resetting} onOpenChange={setResetting} title="Reset this paper portfolio?" typed="RESET" destructive confirmLabel="Reset portfolio"
        description="All simulated orders, trades, holdings and valuations are deleted and cash returns to the initial capital." onConfirm={() => reset.mutate()} loading={reset.isPending} />
      <ConfirmDialog open={deleting} onOpenChange={setDeleting} title="Delete this portfolio?" typed={p?.name} destructive confirmLabel="Delete"
        description="This permanently removes the portfolio and its history." onConfirm={() => del.mutate()} loading={del.isPending} />
    </div>
  );
}
