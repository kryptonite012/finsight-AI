import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BarChart3, BellPlus, Building2, LineChart, Newspaper, RefreshCw, ShoppingCart, Star } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { date, pct } from "@/lib/format";
import { cn } from "@/lib/utils";
import { compactNum, exchangesOf, price, useLiveInterval, type Quote } from "@/lib/market";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock, Notice } from "@/components/ui/feedback";
import { KV } from "@/components/ui/page";
import { PriceChart } from "@/components/charts";
import { ChangeText, FreshnessNote, IntradayChart, MarketStatusPill, NewsList } from "@/components/market/widgets";
import { TradeDialog } from "@/components/market/OrderForm";

const RANGES: { key: string; label: string; intraday?: "1d" | "5d" | "1mo"; days?: number }[] = [
  { key: "1d", label: "1D", intraday: "1d" }, { key: "5d", label: "5D", intraday: "5d" }, { key: "1mo", label: "1M", intraday: "1mo" },
  { key: "6m", label: "6M", days: 182 }, { key: "1y", label: "1Y", days: 365 }, { key: "5y", label: "5Y", days: 365 * 5 },
];

function isoDaysAgo(n: number) {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return d.toISOString().slice(0, 10);
}

export default function StockDetail() {
  const { id } = useParams();
  const sid = Number(id);
  const nav = useNavigate();
  const interval = useLiveInterval(15_000);
  const [range, setRange] = useState("1d");
  const [trade, setTrade] = useState<"BUY" | "SELL" | null>(null);
  const r = RANGES.find((x) => x.key === range)!;

  const quote = useQuery<Quote[]>({ queryKey: ["market", "live-quotes", String(sid)], queryFn: () => api("/market/live-quotes", { query: { symbol_ids: sid } }),
    refetchInterval: interval, enabled: !!sid });
  const summary = useQuery({ queryKey: ["market", "summary", sid], queryFn: () => api(`/market/symbols/${sid}/summary`), enabled: !!sid });
  const intraday = useQuery({ queryKey: ["market", "intraday", sid, r.intraday], queryFn: () => api("/market/intraday", { query: { symbol_id: sid, range: r.intraday } }),
    enabled: !!sid && !!r.intraday, refetchInterval: r.intraday === "1d" ? Math.max(interval, 30_000) : false });
  const hist = useQuery({ queryKey: ["market", "history", sid, "full"], queryFn: () => api("/market/history", { query: { symbol_id: sid, start: isoDaysAgo(365 * 5 + 10) } }),
    enabled: !!sid, staleTime: 300_000 });
  const news = useQuery({ queryKey: ["market", "symbol-news", sid], queryFn: () => api(`/market/symbols/${sid}/news`, { query: { limit: 30 } }), enabled: !!sid,
    refetchInterval: (q) => ((q.state.data as any)?.refreshing ? 5_000 : 300_000) });
  const watchlists = useQuery({ queryKey: ["watchlists"], queryFn: () => api("/watchlists") });
  const addWatch = useAction((wid: number) => api(`/watchlists/${wid}/items`, { method: "POST", body: { symbol_id: sid } }),
    { success: "Added to watchlist", invalidate: [["watchlists"]] });
  const createWatch = useAction(() => api("/watchlists", { method: "POST", body: { name: "My watchlist" } }),
    { invalidate: [["watchlists"]], onSuccess: (w: any) => addWatch.mutate(w.id) });

  const sym = summary.data?.symbol;
  const q = quote.data?.[0];
  const bars: any[] = hist.data?.bars ?? [];
  const shown = useMemo(() => (r.days ? bars.filter((b) => b.date >= isoDaysAgo(r.days!)) : bars), [bars, r.days]);
  const stats = useMemo(() => {
    const year = bars.filter((b) => b.date >= isoDaysAgo(365));
    if (!year.length) return null;
    const closes = year.map((b) => b.close).filter((x) => x != null);
    const first = closes[0], last = closes[closes.length - 1];
    return { hi: Math.max(...year.map((b) => b.high ?? b.close)), lo: Math.min(...year.map((b) => b.low ?? b.close)), ret1y: last / first - 1,
      vol: bars[bars.length - 1]?.vol_20, rsi: bars[bars.length - 1]?.rsi_14, avgVol: year.slice(-20).reduce((a, b) => a + (b.volume ?? 0), 0) / Math.min(20, year.length) };
  }, [bars]);
  const isIndex = sym?.asset_type === "index";

  if (summary.isLoading) return <LoadingBlock rows={10} />;
  if (summary.error) return <ErrorState error={summary.error} onRetry={() => summary.refetch()} />;
  if (!sym) return <EmptyState title="Symbol not found" />;
  const symLite = { id: sym.id, ticker: sym.ticker, name: sym.name, exchange: sym.exchange, asset_type: sym.asset_type, is_demo: sym.is_demo, listed_on: sym.listed_on };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight md:text-2xl">{sym.name}</h1>
            {exchangesOf(sym).map((e: string) => <Badge key={e} tone="info">{e}</Badge>)}
            {isIndex && <Badge>Index</Badge>}
            <MarketStatusPill />
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            <span className="num font-semibold text-foreground">{sym.ticker}</span>
            {sym.bse_code && <> · BSE {sym.bse_code}</>}{sym.isin && <> · ISIN {sym.isin}</>}{sym.sector && <> · {sym.sector}</>}
          </p>
          <div className="mt-3 flex flex-wrap items-baseline gap-3">
            <span className="num text-3xl font-semibold tracking-tight md:text-4xl">{q?.available ? `${isIndex ? "" : "₹"}${price(q.price)}` : "—"}</span>
            <ChangeText q={q} abs className="text-base font-medium" />
            {quote.isFetching && <RefreshCw className="size-3.5 animate-spin text-muted-foreground" aria-label="Refreshing" />}
          </div>
          <div className="mt-1"><FreshnessNote q={q} /></div>
        </div>
        <div className="flex flex-wrap gap-2">
          {!isIndex && <>
            <Button onClick={() => setTrade("BUY")}><ShoppingCart /> Buy</Button>
            <Button variant="destructive" onClick={() => setTrade("SELL")}>Sell</Button>
          </>}
          {watchlists.data?.length ? (
            <Select aria-label="Add to watchlist" value="" onChange={(e) => e.target.value && addWatch.mutate(Number(e.target.value))} className="w-40">
              <option value="">☆ Watchlist…</option>
              {watchlists.data.map((w: any) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </Select>
          ) : <Button variant="secondary" onClick={() => createWatch.mutate()}><Star /> Watch</Button>}
          <Button variant="secondary" onClick={() => nav(`/app/alerts?symbol=${sid}`)}><BellPlus /> Alert</Button>
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
        <div className="space-y-4">
          <Card>
            <CardHeader title="Price chart" icon={<LineChart />}
              description={r.intraday ? "Intraday · times in IST · dashed line = previous close" : "Daily candles (as traded) with 20/50-day averages"}
              actions={<div className="flex gap-0.5 rounded-md bg-muted/60 p-0.5">{RANGES.map((x) => (
                <button key={x.key} type="button" onClick={() => setRange(x.key)} aria-pressed={range === x.key}
                  className={cn("rounded px-2.5 py-1 text-xs font-medium", range === x.key ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground")}>{x.label}</button>
              ))}</div>} />
            <CardBody>
              {r.intraday ? (
                intraday.isLoading ? <LoadingBlock rows={8} /> : intraday.data?.available && intraday.data.bars.length ? (
                  <IntradayChart bars={intraday.data.bars} prevClose={r.intraday === "1d" ? intraday.data.quote?.prev_close : null} showTime />
                ) : <EmptyState icon={<BarChart3 />} title="Intraday chart unavailable" description={intraday.data?.reason ?? "The intraday provider returned no data. Try the daily view."} />
              ) : hist.isLoading ? <LoadingBlock rows={8} /> : shown.length ? <PriceChart bars={shown} /> : (
                <EmptyState title="No daily history yet" description="History is fetched on first view and official closes are added every evening." />
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHeader title={isIndex ? "Index news" : "Company news"} icon={<Newspaper />}
              description={news.data?.refreshing ? "Fetching the latest headlines…" : news.data?.checked_at ? `Updated ${date(news.data.checked_at, true)} IST` : news.data?.note}
              actions={news.data?.refreshing ? <RefreshCw className="size-4 animate-spin text-muted-foreground" /> : undefined} />
            {news.isLoading ? <LoadingBlock rows={6} className="p-4" /> : (
              <NewsList items={news.data?.items ?? []} empty={news.data?.refreshing ? "Searching for headlines…" : `No recent headlines found for ${sym.name}.`} />
            )}
          </Card>
        </div>

        <div className="space-y-4">
          <Card>
            <CardHeader title="Key statistics" icon={<Building2 />} />
            <CardBody>
              <KV cols={1} items={[
                ["Open", price(q?.open)],
                ["Day high · low", `${price(q?.high)} · ${price(q?.low)}`],
                ["Previous close", price(q?.prev_close)],
                ["Volume", compactNum(q?.volume)],
                ...(q?.value_traded ? [["Traded value", `₹${compactNum(q.value_traded)}`] as [string, string]] : []),
                ["52-week high · low", stats ? `${price(q?.week52_high ?? stats.hi)} · ${price(q?.week52_low ?? stats.lo)}` : q?.week52_high ? `${price(q.week52_high)} · ${price(q.week52_low)}` : "—"],
                ["1-year return", stats ? <span key="r" className={cn(stats.ret1y >= 0 ? "text-positive" : "text-negative")}>{pct(stats.ret1y, 1, true)}</span> : "—"],
                ["20-day volatility (ann.)", pct(stats?.vol, 1)],
                ["RSI (14)", stats?.rsi != null ? stats.rsi.toFixed(1) : "—"],
                ["Avg volume (20d)", compactNum(stats?.avgVol)],
              ]} />
              <p className="mt-3 text-[11px] text-muted-foreground">Statistics use stored daily bars ({hist.data?.provider ?? "—"}); quote fields use the latest quote above.</p>
            </CardBody>
          </Card>
          {!isIndex && (
            <Card>
              <CardHeader title="Practise trading" icon={<ShoppingCart />} />
              <CardBody className="space-y-2 text-sm">
                <p className="text-muted-foreground">Buy or sell {sym.ticker} in a paper portfolio with virtual money. Market, limit and stop-loss orders, real Indian charges, live prices.</p>
                <div className="grid grid-cols-2 gap-2">
                  <Button onClick={() => setTrade("BUY")}>Buy</Button>
                  <Button variant="destructive" onClick={() => setTrade("SELL")}>Sell</Button>
                </div>
              </CardBody>
            </Card>
          )}
          <Card>
            <CardBody className="space-y-2 text-sm">
              <Link className="text-primary hover:underline" to={`/app/market?symbol=${sid}`}>Advanced analysis: indicators, benchmark, credibility-weighted sentiment →</Link>
              <Notice tone="neutral">Information only, not investment advice. Intraday quotes may be delayed; official closes come from the exchange bhavcopy.</Notice>
            </CardBody>
          </Card>
        </div>
      </div>
      <TradeDialog open={!!trade} onOpenChange={(o) => !o && setTrade(null)} symbol={symLite} side={trade ?? "BUY"} />
    </div>
  );
}
