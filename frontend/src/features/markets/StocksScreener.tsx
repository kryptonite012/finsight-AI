import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Download, Layers, Search } from "lucide-react";
import { api } from "@/lib/api";
import { date } from "@/lib/format";
import { cn } from "@/lib/utils";
import { compactNum, exchangesOf, price, useLiveInterval, useMarketStatus } from "@/lib/market";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { Checkbox } from "@/components/ui/form";
import { ChangeText, MarketStatusPill } from "@/components/market/widgets";

const SORTS: [string, string][] = [["ticker", "Symbol"], ["name", "Name"], ["change_pct", "% change"], ["price", "Price"], ["value", "Traded value"], ["volume", "Volume"]];

function toCsv(rows: any[]) {
  const head = ["ticker", "name", "exchange", "listed_on", "isin", "sector", "price", "change_pct", "volume", "as_of", "price_kind"];
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  return [head.join(","), ...rows.map((r) => [r.ticker, r.name, r.exchange, (r.listed_on ?? []).join("|"), r.isin, r.sector, r.quote?.price,
    r.quote?.change_pct, r.quote?.volume, r.quote?.as_of, r.quote?.kind].map(esc).join(","))].join("\n");
}

export default function StocksScreener() {
  const nav = useNavigate();
  const [sp, setSp] = useSearchParams();
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [debounced, setDebounced] = useState(q);
  const exchange = sp.get("exchange") ?? "";
  const sector = sp.get("sector") ?? "";
  const sort = sp.get("sort") ?? "ticker";
  const direction = sp.get("dir") ?? (sort === "ticker" || sort === "name" ? "asc" : "desc");
  const priced = sp.get("priced") === "1";
  const page = Number(sp.get("page") ?? 1);
  const status = useMarketStatus();
  const interval = useLiveInterval(30_000);
  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(patch)) { if (v) next.set(k, v); else next.delete(k); }
    if (!("page" in patch)) next.delete("page");
    setSp(next, { replace: true });
  };
  useEffect(() => {
    const t = setTimeout(() => { setDebounced(q); if ((sp.get("q") ?? "") !== q) set({ q: q || null }); }, 250);
    return () => clearTimeout(t);
  }, [q]);
  const sectors = useQuery({ queryKey: ["market", "sector-list"], queryFn: () => api("/market/sector-list"), staleTime: 600_000 });
  const data = useQuery({
    queryKey: ["market", "screener", debounced, exchange, sector, sort, direction, priced, page],
    queryFn: () => api("/market/screener", { query: { q: debounced, exchange, sector, sort, direction, priced_only: priced || undefined, page, page_size: 50 } }),
    placeholderData: keepPreviousData,
    refetchInterval: interval,
  });
  const header = (key: string, label: string) => (
    <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" aria-label={`Sort by ${label}`}
      onClick={() => set({ sort: key, dir: sort === key ? (direction === "asc" ? "desc" : "asc") : (key === "ticker" || key === "name" ? "asc" : "desc") })}>
      {label}{sort === key && (direction === "asc" ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" />)}
    </button>
  );
  const exportCsv = () => {
    const blob = new Blob([toCsv(data.data?.items ?? [])], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `finsight-stocks-page${page}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  return (
    <div className="space-y-4">
      <PageHeader title="All stocks" badges={<MarketStatusPill />}
        description={`Every equity listed on NSE (main board and SME) and BSE${status.data ? ` — ${status.data.universe.equities.toLocaleString("en-IN")} companies` : ""}. Search, filter and sort by live or official prices.`}
        actions={<Button variant="secondary" onClick={exportCsv} disabled={!data.data?.items?.length}><Download /> Export page</Button>} />
      <Card className="p-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Company, ticker, ISIN or BSE code" className="pl-9" aria-label="Search stocks" />
          </div>
          <Select aria-label="Exchange" value={exchange} onChange={(e) => set({ exchange: e.target.value || null })} className="w-36">
            <option value="">NSE + BSE</option><option value="NSE">NSE</option><option value="BSE">BSE</option>
          </Select>
          <Select aria-label="Sector" value={sector} onChange={(e) => set({ sector: e.target.value || null })} className="w-56">
            <option value="">All sectors</option>
            {(sectors.data ?? []).map((s: any) => <option key={s.sector} value={s.sector}>{s.sector} ({s.count})</option>)}
          </Select>
          <Select aria-label="Sort" value={sort} onChange={(e) => set({ sort: e.target.value, dir: null })} className="w-48">
            {SORTS.map(([k, l]) => <option key={k} value={k}>Sort: {l}</option>)}
          </Select>
          <Checkbox id="priced" label="Priced only" checked={priced} onChange={(v) => set({ priced: v ? "1" : null })} />
        </div>
      </Card>
      <Card>
        {data.error ? <ErrorState error={data.error} onRetry={() => data.refetch()} /> : (
          <DataTable dense loading={data.isLoading} rows={data.data?.items} rowKey={(r: any) => r.id} onRowClick={(r: any) => nav(`/app/stocks/${r.id}`)}
            empty={<EmptyState icon={<Layers />} title="No companies match" description={status.data?.universe.equities ? "Try a different search or filter." : "The company universe has not been synced yet (see Markets)."} />}
            page={data.data ? { page, pages: data.data.pages, total: data.data.total, onPage: (p) => set({ page: String(p) }) } : undefined}
            columns={[
              { key: "t", header: header("ticker", "Symbol"), cell: (r: any) => (
                <div className="min-w-0">
                  <p className="num font-semibold">{r.ticker}</p>
                  <p className="max-w-[260px] truncate text-[11px] text-muted-foreground">{r.name}</p>
                </div>) },
              { key: "x", header: "Listed", hideOnMobile: true, cell: (r: any) => <span className="flex gap-1">{exchangesOf(r).map((e: string) => <Badge key={e} tone="info">{e}</Badge>)}{r.series && !["EQ", "A", "B"].includes(r.series) && <Badge>{r.series}</Badge>}</span> },
              { key: "s", header: "Sector", hideOnMobile: true, cell: (r: any) => <span className="block max-w-[200px] truncate text-xs text-muted-foreground" title={r.sector}>{r.sector || "—"}</span> },
              { key: "p", header: header("price", "Price (₹)"), align: "right", cell: (r: any) => <span className="num">{r.quote?.available ? price(r.quote.price) : "—"}</span> },
              { key: "c", header: header("change_pct", "Change"), align: "right", cell: (r: any) => <ChangeText q={r.quote} /> },
              { key: "v", header: header("volume", "Volume"), align: "right", hideOnMobile: true, cell: (r: any) => <span className="num text-xs">{compactNum(r.quote?.volume)}</span> },
              { key: "a", header: "As of", align: "right", hideOnMobile: true, cell: (r: any) => r.quote?.available ? (
                <span className={cn("text-[11px]", r.quote.kind === "eod" ? "text-muted-foreground" : "text-info")}>{r.quote.kind === "eod" ? `close ${date(r.quote.as_of)}` : "live"}</span>) : <span className="text-[11px] text-muted-foreground">—</span> },
            ]} />
        )}
      </Card>
      <p className="text-[11px] text-muted-foreground">“close” = official exchange closing price (bhavcopy). “live” = intraday quote from an unofficial source, refreshed when the stock is viewed, held or watched; it may be delayed.</p>
    </div>
  );
}
