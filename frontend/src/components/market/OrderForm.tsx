import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { date, money } from "@/lib/format";
import { price } from "@/lib/market";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/form";
import { KV } from "@/components/ui/page";
import { Notice } from "@/components/ui/feedback";
import { Dialog } from "@/components/ui/overlay";
import { SymbolPicker, type SymbolLite } from "./SymbolPicker";

type Side = "BUY" | "SELL";
type OrderType = "MARKET" | "LIMIT" | "SL";

const TYPE_HELP: Record<OrderType, string> = {
  MARKET: "Fills now at the latest observed price plus slippage.",
  LIMIT: "Fills only at your price or better (BUY at or below, SELL at or above). Otherwise it waits.",
  SL: "Stop-loss: becomes a market order once the price crosses the trigger (SELL at or below, BUY at or above).",
};

/** Simulated order ticket. ``fixedSymbol`` locks the symbol (stock page); otherwise a search picker is shown. */
export function OrderForm({ pid, mode, fixedSymbol, initialSide = "BUY", holdings = [], onDone }: {
  pid: number; mode: string; fixedSymbol?: SymbolLite | null; initialSide?: Side; holdings?: any[]; onDone?: () => void;
}) {
  const [sym, setSym] = useState<SymbolLite | null>(fixedSymbol ?? null);
  const [side, setSide] = useState<Side>(initialSide);
  const [type, setType] = useState<OrderType>("MARKET");
  const [qty, setQty] = useState(1);
  const [limit, setLimit] = useState<string>("");
  useEffect(() => { if (fixedSymbol) setSym(fixedSymbol); }, [fixedSymbol]);
  // Start with a tradable symbol so the ticket is usable immediately (the picker can change it)
  const first = useQuery({ queryKey: ["market", "first-tradable", mode], enabled: !fixedSymbol,
    queryFn: () => api("/market/symbols", { query: { mode: mode === "demo" ? "demo" : "real", asset_type: "equity", with_data: true, page_size: 1 } }) });
  useEffect(() => { if (!fixedSymbol && !sym && first.data?.items?.[0]) setSym(first.data.items[0]); }, [first.data, fixedSymbol, sym]);
  useEffect(() => setSide(initialSide), [initialSide]);
  const sid = sym?.id;
  const preview = useQuery({ queryKey: ["cost-preview", pid, sid, side, qty], enabled: !!sid && qty > 0, retry: false,
    queryFn: () => api(`/portfolios/${pid}/cost-preview`, { query: { symbol_id: sid, side, quantity: qty } }) });
  const ref = preview.data?.reference_price as number | undefined;
  useEffect(() => { if (ref && type !== "MARKET" && !limit) setLimit(ref.toFixed(2)); }, [ref, type, limit]);
  const place = useAction(() => api(`/portfolios/${pid}/orders`, { method: "POST", body: {
    symbol_id: sid, side, quantity: qty, order_type: type,
    limit_price: type === "LIMIT" ? Number(limit) : undefined, trigger_price: type === "SL" ? Number(limit) : undefined,
  } }), {
    success: (r: any) => r.status === "filled" ? `Simulated ${r.side} ${r.quantity} ${r.ticker} filled at ${price(r.trade?.price)}`
      : r.status === "open" ? `${r.order_type} order for ${r.quantity} ${r.ticker} is open — it fills when the price condition is met`
      : `Order rejected: ${r.reject_reason}`,
    invalidate: [["portfolios"], ["portfolio"], ["overview"]],
    onSuccess: (r: any) => { if (r.status !== "rejected") onDone?.(); },
  });
  const held = holdings.find((h) => h.symbol_id === sid);
  const ch = preview.data?.charges;
  const priceOk = type === "MARKET" || Number(limit) > 0;
  return (
    <div className="space-y-3">
      {!fixedSymbol && (
        <Field label="Symbol" htmlFor="of-sym">
          <SymbolPicker id="of-sym" value={sym} onChange={setSym} mode={mode === "demo" ? "demo" : "real"} assetType="equity" withData={mode === "demo"} />
        </Field>
      )}
      <div className="grid grid-cols-2 gap-2">
        {(["BUY", "SELL"] as const).map((s) => (
          <Button key={s} type="button" variant={side === s ? (s === "BUY" ? "default" : "destructive") : "secondary"} onClick={() => setSide(s)} aria-pressed={side === s}>{s}</Button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Order type" htmlFor="of-type">
          <Select id="of-type" value={type} onChange={(e) => { setType(e.target.value as OrderType); setLimit(ref ? ref.toFixed(2) : ""); }}>
            <option value="MARKET">Market</option><option value="LIMIT">Limit</option><option value="SL">Stop-loss (SL-M)</option>
          </Select>
        </Field>
        <Field label={`Quantity${held ? ` · hold ${held.quantity}` : ""}`} htmlFor="of-qty">
          <Input id="of-qty" type="number" min={1} value={qty} onChange={(e) => setQty(Math.max(0, Math.floor(Number(e.target.value))))} />
        </Field>
      </div>
      {type !== "MARKET" && (
        <Field label={type === "LIMIT" ? "Limit price (₹)" : "Trigger price (₹)"} htmlFor="of-px" hint={TYPE_HELP[type]}>
          <Input id="of-px" type="number" step="0.05" min={0} value={limit} onChange={(e) => setLimit(e.target.value)} />
        </Field>
      )}
      {type === "MARKET" && <p className="text-[11px] text-muted-foreground">{TYPE_HELP.MARKET}</p>}
      {preview.error ? <Notice tone="warning">No price is available for this symbol yet.</Notice> : preview.data && (
        <div className="rounded-md bg-muted/40 p-3 text-xs">
          <KV cols={1} items={[
            ["Reference price", `${money(preview.data.reference_price, true)} (${date(preview.data.price_date)})`],
            ["Est. execution", money(type === "LIMIT" && Number(limit) ? (side === "BUY" ? Math.min(preview.data.execution_price, Number(limit)) : Math.max(preview.data.execution_price, Number(limit))) : preview.data.execution_price, true)],
            ["Gross value", money(preview.data.gross_value, true)],
            ["STT · stamp duty", `${money(ch.stt, true)} · ${money(ch.stamp_duty, true)}`],
            ["Exchange · SEBI · GST", `${money(ch.exchange_txn, true)} · ${money(ch.sebi_fee, true)} · ${money(ch.gst, true)}`],
            ["Total charges", <b key="t">{money(ch.total, true)}</b>],
          ]} />
          <p className="mt-2 text-muted-foreground">{preview.data.price_basis}</p>
        </div>
      )}
      <Button className="w-full" variant={side === "BUY" ? "default" : "destructive"} onClick={() => place.mutate()} loading={place.isPending}
        disabled={!sid || qty <= 0 || !priceOk}>
        Place simulated {type === "MARKET" ? "" : type === "SL" ? "stop-loss " : "limit "}{side.toLowerCase()} order
      </Button>
      <p className="text-[11px] text-muted-foreground">Paper trading only — no real money, nothing is sent to a broker. Long-only, whole shares, Indian delivery charges applied.</p>
    </div>
  );
}

/** Buy/Sell dialog for a stock page: picks (or creates) a real-data paper portfolio, then shows the order form. */
export function TradeDialog({ open, onOpenChange, symbol, side }: { open: boolean; onOpenChange: (o: boolean) => void; symbol: SymbolLite | null; side: Side }) {
  const nav = useNavigate();
  const mode = symbol?.is_demo ? "demo" : "real";
  const list = useQuery({ queryKey: ["portfolios"], queryFn: () => api("/portfolios"), enabled: open });
  const mine = (list.data ?? []).filter((p: any) => p.data_mode === mode);
  const [pid, setPid] = useState<number | null>(null);
  useEffect(() => { if (mine.length && !mine.some((p: any) => p.id === pid)) setPid(mine[0].id); }, [mine, pid]);
  const create = useAction(() => api("/portfolios", { method: "POST", body: {
    name: mode === "real" ? `Live paper portfolio ${Math.floor(Math.random() * 900 + 100)}` : "Demo paper portfolio",
    initial_capital: 1_000_000, data_mode: mode, max_position_weight: 0.25,
  } }), { success: "Paper portfolio created with ₹10,00,000 virtual cash", invalidate: [["portfolios"]], onSuccess: (p: any) => setPid(p.id) });
  const p = mine.find((x: any) => x.id === pid);
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={`${side === "BUY" ? "Buy" : "Sell"} ${symbol?.ticker ?? ""}`}
      description="Simulated order in a paper portfolio with virtual money.">
      {list.isLoading ? <p className="text-sm text-muted-foreground">Loading portfolios…</p> : !mine.length ? (
        <div className="space-y-3 text-sm">
          <p>You don't have a {mode === "real" ? "live-market" : "demo"} paper portfolio yet.</p>
          <Button onClick={() => create.mutate()} loading={create.isPending}>Create one with ₹10,00,000 virtual cash</Button>
        </div>
      ) : (
        <div className="space-y-3">
          <Field label="Portfolio" htmlFor="td-p">
            <Select id="td-p" value={pid ?? ""} onChange={(e) => setPid(Number(e.target.value))}>
              {mine.map((x: any) => <option key={x.id} value={x.id}>{x.name} · cash {money(x.valuation?.cash)}</option>)}
            </Select>
          </Field>
          {p && <OrderForm key={`${p.id}-${symbol?.id}`} pid={p.id} mode={mode} fixedSymbol={symbol} initialSide={side}
            holdings={p.valuation?.holdings ?? []} onDone={() => onOpenChange(false)} />}
          <Button variant="link" size="sm" onClick={() => nav(`/app/portfolio?id=${pid}`)}>Open portfolio</Button>
        </div>
      )}
    </Dialog>
  );
}
