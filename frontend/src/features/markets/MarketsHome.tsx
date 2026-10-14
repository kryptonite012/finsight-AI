import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Activity, Building2, Gauge, Layers, Newspaper, RefreshCw, TrendingDown, TrendingUp } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";
import { date } from "@/lib/format";
import { cn } from "@/lib/utils";
import { changeTone, istTime, price, signedPct, useIndices, useLiveInterval, useMarketStatus, type Quote } from "@/lib/market";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge, EmptyState, LoadingBlock, Notice } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { Tabs, TabsContent, TabsList, TabsTrigger, Tip } from "@/components/ui/overlay";
import { ChangeText, FreshnessNote, MarketStatusPill, NewsList, QuoteRowLink } from "@/components/market/widgets";

function IndexCard({ q }: { q: Quote }) {
  const range = q.high != null && q.low != null && q.high > q.low && q.price != null ? (q.price - q.low) / (q.high - q.low) : null;
  return (
    <Link to={`/app/stocks/${q.symbol_id}`} className="group rounded-lg border bg-card p-4 shadow-card transition-colors hover:border-primary/40">
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium text-muted-foreground group-hover:text-foreground">{q.name}</p>
        {q.kind === "eod" && <Badge>close</Badge>}
      </div>
      <p className="num mt-2 text-2xl font-semibold tracking-tight">{q.available ? price(q.price) : "—"}</p>
      <ChangeText q={q} abs className="text-sm" />
      {range != null && (
        <div className="mt-3">
          <div className="relative h-1 rounded-full bg-muted">
            <span className="absolute -top-1 h-3 w-0.5 rounded bg-foreground" style={{ left: `${Math.min(100, Math.max(0, range * 100))}%` }} />
          </div>
          <div className="num mt-1 flex justify-between text-[10px] text-muted-foreground"><span>L {price(q.low)}</span><span>H {price(q.high)}</span></div>
        </div>
      )}
      {!q.available && <p className="mt-1 text-[11px] text-muted-foreground">Not available from the quote provider right now</p>}
    </Link>
  );
}

function Breadth({ b }: { b: { advances: number; declines: number; unchanged: number; total: number } }) {
  const a = (b.advances / Math.max(b.total, 1)) * 100;
  const d = (b.declines / Math.max(b.total, 1)) * 100;
  return (
    <div>
      <div className="flex h-2.5 overflow-hidden rounded-full bg-muted" role="img" aria-label={`${b.advances} advances, ${b.declines} declines`}>
        <div className="bg-positive" style={{ width: `${a}%` }} />
        <div className="bg-muted-foreground/40" style={{ width: `${100 - a - d}%` }} />
        <div className="bg-negative" style={{ width: `${d}%` }} />
      </div>
      <div className="num mt-2 flex justify-between text-xs">
        <span className="text-positive">▲ {b.advances.toLocaleString("en-IN")} advances</span>
        <span className="text-muted-foreground">{b.unchanged} unchanged</span>
        <span className="text-negative">{b.declines.toLocaleString("en-IN")} declines ▼</span>
      </div>
    </div>
  );
}

function Movers() {
  const interval = useLiveInterval(30_000);
  const [exch, setExch] = useState("");
  const q = (kind: string) => ({
    queryKey: ["market", "movers", kind, exch],
    queryFn: () => api("/market/movers", { query: { kind, exchange: exch, limit: 10 } }),
    refetchInterval: interval,
  });
  const gainers = useQuery(q("gainers"));
  const losers = useQuery(q("losers"));
  const active = useQuery(q("active"));
  const list = (r: any) => r.isLoading ? <LoadingBlock rows={6} className="p-4" /> : (r.data?.items ?? []).length === 0
    ? <EmptyState title="No prices yet" description="Movers appear once official closes or live quotes have been loaded." />
    : <div className="divide-y">{r.data.items.map((s: any) => <QuoteRowLink key={s.id} q={{ ...s.quote, id: s.id }} />)}</div>;
  return (
    <Card>
      <CardHeader title="Top movers" icon={<Activity />} description={gainers.data?.as_of ? `Latest session · prices ≥ ₹10, volume ≥ 10,000 · ${date(gainers.data.as_of)}` : "Latest session"}
        actions={<div className="flex gap-1">{["", "NSE", "BSE"].map((e) => <Button key={e} size="sm" variant={exch === e ? "secondary" : "ghost"} onClick={() => setExch(e)}>{e || "All"}</Button>)}</div>} />
      <Tabs defaultValue="gainers">
        <div className="px-4 pt-3"><TabsList>
          <TabsTrigger value="gainers"><TrendingUp className="mr-1 inline size-3.5" />Gainers</TabsTrigger>
          <TabsTrigger value="losers"><TrendingDown className="mr-1 inline size-3.5" />Losers</TabsTrigger>
          <TabsTrigger value="active">Most active</TabsTrigger>
        </TabsList></div>
        <TabsContent value="gainers">{list(gainers)}</TabsContent>
        <TabsContent value="losers">{list(losers)}</TabsContent>
        <TabsContent value="active">{list(active)}</TabsContent>
      </Tabs>
    </Card>
  );
}

function SectorGrid({ sectors, onPick }: { sectors: any[]; onPick: (s: string) => void }) {
  if (!sectors.length) return <EmptyState title="No sector data yet" />;
  const max = Math.max(...sectors.map((s) => Math.abs(s.avg_change_pct)), 0.005);
  return (
    <div className="grid grid-cols-2 gap-2 p-4 sm:grid-cols-3 lg:grid-cols-4">
      {sectors.slice(0, 24).map((s) => {
        const t = Math.min(1, Math.abs(s.avg_change_pct) / max);
        const pos = s.avg_change_pct >= 0;
        return (
          <button key={s.sector} type="button" onClick={() => onPick(s.sector)}
            className="rounded-md border p-2.5 text-left transition-colors hover:border-primary/50"
            style={{ background: `hsl(var(--${pos ? "positive" : "negative"}) / ${0.06 + 0.22 * t})` }}>
            <p className="truncate text-xs font-medium" title={s.sector}>{s.sector}</p>
            <p className={cn("num text-sm font-semibold", changeTone(s.avg_change_pct))}>{signedPct(s.avg_change_pct)}</p>
            <p className="num text-[10px] text-muted-foreground">{s.advances}▲ {s.declines}▼ · {s.count} cos</p>
          </button>
        );
      })}
    </div>
  );
}

export default function MarketsHome() {
  const nav = useNavigate();
  const { user } = useAuth();
  const status = useMarketStatus();
  const interval = useLiveInterval(30_000);
  const headline = useIndices("headline");
  const all = useIndices("all");
  const sectors = useQuery({ queryKey: ["market", "sectors"], queryFn: () => api("/market/sectors"), refetchInterval: interval });
  const news = useQuery({ queryKey: ["market", "news"], queryFn: () => api("/market/news", { query: { limit: 25 } }), refetchInterval: 120_000 });
  const sync = useAction(() => api("/market/universe/sync", { method: "POST" }), { success: "Sync started — companies and recent official closes are being imported", invalidate: [["market"]] });
  const st = status.data;
  const empty = st && st.universe.equities < 100;
  const sectoral = (all.data?.items ?? []).filter((q) => q.group === "sectoral");
  return (
    <div className="space-y-4">
      <PageHeader title="Markets" description="NIFTY, SENSEX and sector indices, market breadth, top movers and the latest market news for NSE & BSE."
        badges={<MarketStatusPill />}
        actions={<>
          {st && <Tip content="Listed companies tracked (NSE main board + SME and BSE, merged by ISIN) and how many have a price.">
            <span className="hidden text-xs text-muted-foreground sm:inline"><Building2 className="mr-1 inline size-3.5" />{st.universe.equities.toLocaleString("en-IN")} companies · {st.universe.with_price.toLocaleString("en-IN")} priced</span>
          </Tip>}
          <Button variant="secondary" onClick={() => nav("/app/stocks")}><Layers /> All stocks</Button>
        </>} />

      {empty && (
        <Notice tone="warning" title="The full NSE/BSE universe has not been loaded yet" icon={<Building2 />}>
          The worker downloads the official exchange company lists and end-of-day prices automatically on first start.
          {user?.role === "admin" ? <> If your host blocks the exchanges, upload the files under Data Sources. <Button size="sm" variant="link" onClick={() => sync.mutate()}>Sync now</Button></>
            : " Ask an administrator to run the sync."}
        </Notice>
      )}

      {headline.isLoading ? <LoadingBlock rows={3} /> : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 2xl:grid-cols-7">
          {(headline.data?.items ?? []).map((q) => <IndexCard key={q.symbol_id} q={q} />)}
        </div>
      )}
      {headline.data?.items?.[0] && <p className="-mt-2 text-[11px] text-muted-foreground"><FreshnessNote q={headline.data.items[0]} /> · refreshes automatically</p>}

      <div className="grid gap-4 xl:grid-cols-[1fr_380px]">
        <div className="space-y-4">
          <Card>
            <CardHeader title="Market breadth & sectors" icon={<Gauge />}
              description={sectors.data?.latest_quote_at ? `Equities with a price in the latest session · ${istTime(sectors.data.latest_quote_at, true)} IST` : "Latest session"} />
            {sectors.data?.breadth && <CardBody className="border-b"><Breadth b={sectors.data.breadth} /></CardBody>}
            {sectors.isLoading ? <LoadingBlock rows={4} className="p-4" /> : <SectorGrid sectors={sectors.data?.sectors ?? []} onPick={(s) => nav(`/app/stocks?sector=${encodeURIComponent(s)}`)} />}
          </Card>
          <Card>
            <CardHeader title="Sectoral indices" icon={<Layers />} />
            {all.isLoading ? <LoadingBlock rows={4} className="p-4" /> : (
              <div className="grid divide-y sm:grid-cols-2 sm:divide-y-0">
                {sectoral.map((q) => (
                  <Link key={q.symbol_id} to={`/app/stocks/${q.symbol_id}`} className="flex items-center justify-between gap-3 border-b px-4 py-2.5 hover:bg-muted/40">
                    <span className="text-sm">{q.name}</span>
                    <span className="text-right"><span className="num block text-sm">{q.available ? price(q.price) : "—"}</span><ChangeText q={q} className="text-[11px]" /></span>
                  </Link>
                ))}
              </div>
            )}
          </Card>
          <Card>
            <CardHeader title="Market news" icon={<Newspaper />} description="Publisher feeds and NIFTY / SENSEX headlines, each scored for sentiment and credibility"
              actions={<Button size="sm" variant="ghost" onClick={() => news.refetch()} aria-label="Refresh news"><RefreshCw className={cn(news.isFetching && "animate-spin")} /></Button>} />
            {news.isLoading ? <LoadingBlock rows={6} className="p-4" /> : <NewsList items={news.data?.items ?? []} empty="No market headlines yet. They are fetched by the worker every 15 minutes." />}
          </Card>
        </div>
        <div className="space-y-4">
          <Movers />
          <Card>
            <CardHeader title="Volatility" />
            <CardBody>
              {(() => {
                const vix = (all.data?.items ?? []).find((q) => q.ticker === "INDIAVIX");
                if (!vix?.available) return <p className="text-sm text-muted-foreground">India VIX unavailable.</p>;
                return (
                  <div>
                    <p className="text-xs text-muted-foreground">India VIX — expected 30-day volatility of NIFTY 50</p>
                    <p className="num mt-1 text-2xl font-semibold">{price(vix.price)} <ChangeText q={vix} className="text-sm" /></p>
                    <p className="mt-1 text-xs text-muted-foreground">{(vix.price ?? 0) < 13 ? "Calm" : (vix.price ?? 0) < 20 ? "Normal" : "Elevated"} volatility regime (rule of thumb, not a forecast)</p>
                  </div>
                );
              })()}
            </CardBody>
          </Card>
          <p className="px-1 text-[11px] leading-relaxed text-muted-foreground">
            Intraday values come from an unofficial public source and may be delayed. Official closing prices come from the NSE/BSE bhavcopies
            (last loaded: {st?.universe.last_official_close ? date(st.universe.last_official_close) : "not yet"}). L = lakh, Cr = crore.
            Information only — not investment advice.
          </p>
        </div>
      </div>
    </div>
  );
}
