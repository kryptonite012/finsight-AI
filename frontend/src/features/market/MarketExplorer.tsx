import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BellPlus, CandlestickChart, Info, Newspaper, Star } from "lucide-react";
import { api } from "@/lib/api";
import { useAction, useDateRange } from "@/lib/hooks";
import { date, fixed, money, number, pct, toneOf } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/form";
import { Badge, CredibilityBadge, DemoBadge, EmptyState, ErrorState, LoadingBlock, SentimentBadge } from "@/components/ui/feedback";
import { PageHeader, Stat } from "@/components/ui/page";
import { Tabs, TabsContent, TabsList, TabsTrigger, Tip } from "@/components/ui/overlay";
import { AreaSeriesChart, BarSeriesChart, LineSeriesChart, PriceChart } from "@/components/charts";
import { DataTable } from "@/components/ui/data-table";
import { SymbolPicker } from "@/components/market/SymbolPicker";
import { useSymbol } from "@/lib/market";

export default function MarketExplorer() {
  const [sp, setSp] = useSearchParams();
  const nav = useNavigate();
  const { range } = useDateRange();
  const symbols = useQuery({ queryKey: ["market", "symbols-default"], queryFn: () => api("/market/symbols", { query: { page_size: 5, with_data: true, asset_type: "equity" } }) });
  const indexList = useQuery({ queryKey: ["market", "symbols-index"], queryFn: () => api("/market/symbols", { query: { page_size: 100, asset_type: "index" } }) });
  const list: any[] = symbols.data?.items ?? [];
  const indices: any[] = indexList.data?.items ?? [];
  const symbolId = Number(sp.get("symbol")) || list[0]?.id;
  const symQ = useSymbol(symbolId);
  const sym = symQ.data;
  const benchDefault = (indices.find((s) => s.ticker === "NIFTY50" && s.is_demo === sym?.is_demo) ?? indices.find((s) => s.is_demo === sym?.is_demo))?.id;
  const [bench, setBench] = useState<number | undefined>();
  useEffect(() => setBench(benchDefault), [benchDefault]);

  const hist = useQuery({
    queryKey: ["market", "history", symbolId, range.start, range.end],
    queryFn: () => api("/market/history", { query: { symbol_id: symbolId, start: range.start, end: range.end } }),
    enabled: !!symbolId,
  });
  const summary = useQuery({ queryKey: ["market", "summary", symbolId], queryFn: () => api(`/market/symbols/${symbolId}/summary`), enabled: !!symbolId });
  const sent = useQuery({ queryKey: ["market", "sentiment", symbolId], queryFn: () => api("/market/sentiment-history", { query: { symbol_id: symbolId, days: 500 } }), enabled: !!symbolId });
  const cas = useQuery({ queryKey: ["market", "ca", symbolId], queryFn: () => api("/market/corporate-actions", { query: { symbol_id: symbolId } }), enabled: !!symbolId });
  const cmp = useQuery({
    queryKey: ["market", "bench", symbolId, bench, range.start],
    queryFn: () => api("/market/benchmarks", { query: { symbol_id: symbolId, benchmark_id: bench, start: range.start } }),
    enabled: !!symbolId && !!bench && sym?.asset_type === "equity",
  });
  const watchlists = useQuery({ queryKey: ["watchlists"], queryFn: () => api("/watchlists") });
  const addWatch = useAction((wid: number) => api(`/watchlists/${wid}/items`, { method: "POST", body: { symbol_id: symbolId } }),
    { success: "Added to watchlist", invalidate: [["watchlists"]] });

  const bars: any[] = hist.data?.bars ?? [];
  const last = bars[bars.length - 1];
  const stats = useMemo(() => {
    if (!bars.length) return null;
    const closes = bars.map((b) => b.close).filter((x) => x != null);
    const r = bars.map((b) => b.ret_1d).filter((x) => x != null);
    return { hi: Math.max(...closes), lo: Math.min(...closes), periodRet: closes[closes.length - 1] / closes[0] - 1, bestDay: Math.max(...r), worstDay: Math.min(...r) };
  }, [bars]);

  if (symbols.isLoading) return <LoadingBlock rows={10} />;
  if (symbols.error) return <ErrorState error={symbols.error} onRetry={() => symbols.refetch()} />;
  if (!list.length && !symbolId) return <Card><EmptyState icon={<CandlestickChart />} title="No market data" description="Load demo data or import history in Data Sources." action={<Button onClick={() => nav("/app/data-sources")}>Open Data Sources</Button>} /></Card>;

  return (
    <div className="space-y-4">
      <PageHeader title="Market Explorer" description="Daily OHLCV, indicators, benchmark comparison and the credibility-weighted news signal for one symbol."
        badges={sym?.is_demo ? <DemoBadge /> : sym ? <Badge tone="info">{sym.exchange}</Badge> : undefined}
        actions={<>
          <SymbolPicker className="w-72" value={sym ?? null} onChange={(s) => setSp({ symbol: String(s.id) })} />
          {sym && !sym.is_demo && !sym.exchange.startsWith("USER-") && <Button variant="secondary" onClick={() => nav(`/app/stocks/${sym.id}`)}>Live quote & news</Button>}
          {watchlists.data?.length ? (
            <Select aria-label="Add to watchlist" value="" onChange={(e) => e.target.value && addWatch.mutate(Number(e.target.value))} className="w-44">
              <option value="">☆ Add to watchlist…</option>
              {watchlists.data.map((w: any) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </Select>
          ) : <Button variant="secondary" onClick={() => nav("/app/watchlist")}><Star /> Watchlist</Button>}
          <Button variant="secondary" onClick={() => nav(`/app/alerts?symbol=${symbolId}`)}><BellPlus /> Alert</Button>
        </>} />

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Last close" value={last ? money(last.close, true, sym?.currency) : "—"} sub={last ? `${date(last.date)} · ${hist.data?.is_demo ? "synthetic" : "end-of-day"}` : ""} />
        <Stat label="Daily return" value={pct(last?.ret_1d, 2, true)} tone={toneOf(last?.ret_1d)} sub={`Period: ${pct(stats?.periodRet, 1, true)}`} />
        <Stat label="20d volatility (ann.)" value={pct(last?.vol_20, 1)} help="std(daily returns, 20d) × √252 on adjusted closes" sub={`RSI(14): ${fixed(last?.rsi_14, 1)}`} />
        <Stat label="Range in period" value={stats ? `${number(stats.lo)} – ${number(stats.hi)}` : "—"} sub={stats ? `Best ${pct(stats.bestDay, 1, true)} · worst ${pct(stats.worstDay, 1, true)}` : ""} />
      </div>

      <Card>
        <CardHeader title={`${sym?.ticker ?? ""} price`} description={<span>Candles: as-traded OHLC · <span style={{ color: "#c98500" }}>SMA20</span> · <span style={{ color: "#9085e9" }}>SMA50</span> (adjusted) · volume</span>}
          actions={<Tip content={<pre className="whitespace-pre-wrap text-[10px]">{hist.data?.indicator_formulas}</pre>}><Button size="sm" variant="ghost"><Info /> Formulas</Button></Tip>} />
        <CardBody>
          {hist.isLoading ? <LoadingBlock rows={8} /> : hist.error ? <ErrorState error={hist.error} compact /> : bars.length ? <PriceChart bars={bars} /> : <EmptyState title="No bars in this range" />}
        </CardBody>
      </Card>

      <Tabs defaultValue="sentiment">
        <TabsList>
          <TabsTrigger value="sentiment">Sentiment & credibility</TabsTrigger>
          <TabsTrigger value="benchmark">Benchmark</TabsTrigger>
          <TabsTrigger value="returns">Returns & volume</TabsTrigger>
          <TabsTrigger value="news">Related news</TabsTrigger>
          <TabsTrigger value="actions">Corporate actions</TabsTrigger>
          <TabsTrigger value="data">OHLCV data</TabsTrigger>
        </TabsList>
        <TabsContent value="sentiment">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader title="Daily news signal S(i,t)" description="Credibility-weighted vs unfiltered aggregation at each 15:30 IST cutoff" />
              <CardBody>{sent.isLoading ? <LoadingBlock /> : (
                <LineSeriesChart data={sent.data?.series ?? []} zeroLine format={(v) => v.toFixed(2)} yDomain={[-1, 1]}
                  series={[{ key: "weighted", label: "Credibility-weighted", color: "#3987e5" }, { key: "unfiltered", label: "Unfiltered", color: "#d55181", dashed: true }]} />)}
              </CardBody>
            </Card>
            <Card>
              <CardHeader title="Aggregate credibility confidence c̄(i,t)" description="Gap = no eligible news that day (never treated as misinformation)" />
              <CardBody>{sent.isLoading ? <LoadingBlock /> : (
                <LineSeriesChart data={sent.data?.series ?? []} format={(v) => v.toFixed(2)} yDomain={[0, 1]}
                  series={[{ key: "credibility_confidence", label: "Credibility confidence", color: "#199e70" }]} />)}
              </CardBody>
            </Card>
          </div>
        </TabsContent>
        <TabsContent value="benchmark">
          <Card>
            <CardHeader title="Relative performance (rebased to 100)" actions={
              <Select aria-label="Benchmark" value={bench ?? ""} onChange={(e) => setBench(Number(e.target.value))} className="w-60">
                {indices.map((s) => <option key={s.id} value={s.id}>{s.name}{s.is_demo ? " [demo]" : ""}</option>)}
              </Select>} />
            <CardBody>
              {cmp.data?.mixed_data_warning && <p className="mb-2 text-xs text-warning">Warning: comparing synthetic and real series.</p>}
              {sym?.asset_type !== "equity" ? <EmptyState title="Select an equity to compare" /> : cmp.isLoading ? <LoadingBlock /> : (
                <LineSeriesChart data={cmp.data?.comparison ?? []} format={(v) => v.toFixed(0)}
                  series={[{ key: "symbol", label: sym?.ticker ?? "Symbol", color: "#3987e5" }, { key: "benchmark", label: "Benchmark", color: "#8b93a7", dashed: true }]} />)}
            </CardBody>
          </Card>
        </TabsContent>
        <TabsContent value="returns">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card><CardHeader title="Daily returns (last 120 sessions)" /><CardBody>
              <BarSeriesChart data={bars.slice(-120).map((b) => ({ date: b.date.slice(5), r: b.ret_1d }))} xKey="date" yKey="r" label="Return" colorBySign format={(v) => `${(v * 100).toFixed(1)}%`} />
            </CardBody></Card>
            <Card><CardHeader title="Volume" /><CardBody>
              <AreaSeriesChart data={bars.map((b) => ({ date: b.date, volume: b.volume }))} dataKey="volume" label="Volume" format={(v) => (v / 1e5).toFixed(1) + "L"} />
            </CardBody></Card>
          </div>
        </TabsContent>
        <TabsContent value="news">
          <Card>
            <CardHeader title="Latest linked articles" icon={<Newspaper />} actions={<Button size="sm" variant="ghost" onClick={() => nav(`/app/news?symbol=${symbolId}`)}>Open in News Intelligence</Button>} />
            {(summary.data?.news ?? []).length === 0 ? <EmptyState title="No linked news" /> : (
              <ul className="divide-y">
                {summary.data.news.map((n: any) => (
                  <li key={n.id}><button type="button" className="w-full px-4 py-2.5 text-left hover:bg-muted/40" onClick={() => nav(`/app/news?article=${n.id}`)}>
                    <p className="text-sm">{n.title}</p>
                    <div className="mt-1 flex gap-2 text-[11px] text-muted-foreground"><CredibilityBadge status={n.credibility_status} /><SentimentBadge label={n.sentiment} />{n.publisher} · {date(n.first_seen_at, true)}</div>
                  </button></li>
                ))}
              </ul>
            )}
          </Card>
        </TabsContent>
        <TabsContent value="actions">
          <Card>
            <DataTable rows={cas.data} loading={cas.isLoading} rowKey={(r: any) => r.id} empty={<EmptyState title="No corporate actions recorded" />}
              columns={[
                { key: "d", header: "Ex-date", cell: (r: any) => date(r.ex_date) },
                { key: "t", header: "Type", cell: (r: any) => <Badge>{r.action_type}</Badge> },
                { key: "r", header: "Ratio / amount", align: "right", cell: (r: any) => <span className="num">{r.ratio ?? r.amount ?? "—"}</span> },
                { key: "x", header: "Description", cell: (r: any) => r.description },
                { key: "p", header: "Provider", cell: (r: any) => <span className="text-xs">{r.provider}{r.is_demo ? " (demo)" : ""}</span> },
              ]} />
          </Card>
        </TabsContent>
        <TabsContent value="data">
          <Card>
            <DataTable dense maxHeight="420px" rows={[...bars].reverse().slice(0, 300)} rowKey={(r: any) => r.date}
              columns={[
                { key: "d", header: "Date", cell: (r: any) => date(r.date) },
                ...(["open", "high", "low", "close", "adj_close"] as const).map((k) => ({ key: k, header: k.replace("_", " "), align: "right" as const, cell: (r: any) => <span className="num">{fixed(r[k])}</span> })),
                { key: "v", header: "Volume", align: "right", cell: (r: any) => <span className="num">{number(r.volume)}</span> },
                { key: "r", header: "Return", align: "right", cell: (r: any) => <span className={`num ${toneOf(r.ret_1d) === "negative" ? "text-negative" : toneOf(r.ret_1d) === "positive" ? "text-positive" : ""}`}>{pct(r.ret_1d, 2)}</span> },
                { key: "f", header: "Flags", cell: (r: any) => (r.flags ?? []).map((f: string) => <Badge key={f} tone="warning">{f}</Badge>) },
              ]} />
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
