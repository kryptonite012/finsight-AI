import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BellPlus, Plus, Search, Star, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { istTime, symbolHref, useLiveInterval } from "@/lib/market";
import { useAction } from "@/lib/hooks";
import { ago, date, money, pct, toneOf } from "@/lib/format";
import { Card, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/form";
import { Badge, CredibilityBadge, EmptyState, ErrorState, LoadingBlock, SentimentBadge } from "@/components/ui/feedback";
import { ConfirmDialog, Dialog } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { Sparkline } from "@/components/charts";

export default function WatchlistPage() {
  const nav = useNavigate();
  const lists = useQuery({ queryKey: ["watchlists"], queryFn: () => api("/watchlists") });
  const [wid, setWid] = useState<number | null>(null);
  const [filter, setFilter] = useState("");
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [adding, setAdding] = useState(false);
  const [q, setQ] = useState("");
  const [del, setDel] = useState(false);
  useEffect(() => {
    if (!wid && lists.data?.length) setWid(lists.data[0].id);
  }, [lists.data, wid]);
  const interval = useLiveInterval(20_000, 300_000);
  const ov = useQuery({ queryKey: ["watchlists", wid, "overview"], queryFn: () => api(`/watchlists/${wid}/overview`), enabled: !!wid, refetchInterval: interval });
  const search = useQuery({ queryKey: ["symbol-search", "wl", q], queryFn: () => api("/market/symbols", { query: { q, page_size: 10, asset_type: "equity" } }), enabled: adding });
  const create = useAction(() => api("/watchlists", { method: "POST", body: { name } }), {
    success: "Watchlist created", invalidate: [["watchlists"]], onSuccess: (r: any) => { setWid(r.id); setCreating(false); setName(""); },
  });
  const add = useAction((sid: number) => api(`/watchlists/${wid}/items`, { method: "POST", body: { symbol_id: sid } }), { success: "Symbol added", invalidate: [["watchlists"]] });
  const remove = useAction((iid: number) => api(`/watchlists/${wid}/items/${iid}`, { method: "DELETE" }), { success: "Removed", invalidate: [["watchlists"]] });
  const delList = useAction(() => api(`/watchlists/${wid}`, { method: "DELETE" }), { success: "Watchlist deleted", invalidate: [["watchlists"]], onSuccess: () => { setWid(null); setDel(false); } });

  if (lists.isLoading) return <LoadingBlock rows={8} />;
  if (lists.error) return <ErrorState error={lists.error} onRetry={() => lists.refetch()} />;
  const rows = (ov.data?.items ?? []).filter((r: any) => !filter || `${r.quote.symbol.ticker} ${r.quote.symbol.name}`.toLowerCase().includes(filter.toLowerCase()));

  return (
    <div className="space-y-4">
      <PageHeader title="Watchlist" description="Track symbols with latest available prices, trends, news credibility and sentiment."
        actions={<>
          {lists.data?.length > 0 && (
            <Select aria-label="Watchlist" value={wid ?? ""} onChange={(e) => setWid(Number(e.target.value))} className="w-52">
              {lists.data.map((w: any) => <option key={w.id} value={w.id}>{w.name} ({w.count})</option>)}
            </Select>
          )}
          <Button variant="secondary" onClick={() => setCreating(true)}><Plus /> New list</Button>
          {wid && <Button onClick={() => setAdding(true)}><Star /> Add symbol</Button>}
        </>} />

      {!lists.data?.length ? (
        <Card><EmptyState icon={<Star />} title="No watchlists yet" action={<Button onClick={() => setCreating(true)}>Create a watchlist</Button>} /></Card>
      ) : (
        <Card>
          <CardHeader title={ov.data?.name ?? "Watchlist"} description="Prices are latest stored daily closes (synthetic for demo symbols)."
            actions={<>
              <div className="relative"><Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
                <Input aria-label="Filter symbols" placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} className="w-48 pl-8" /></div>
              <Button size="sm" variant="ghost" className="text-negative" onClick={() => setDel(true)}><Trash2 /> Delete list</Button>
            </>} />
          {ov.error ? <ErrorState error={ov.error} compact /> : (
            <DataTable loading={ov.isLoading} rows={rows} rowKey={(r: any) => r.item_id} onRowClick={(r: any) => nav(symbolHref(r.quote.symbol))}
              empty={<EmptyState title="This watchlist is empty" action={<Button onClick={() => setAdding(true)}>Add a symbol</Button>} />}
              columns={[
                { key: "s", header: "Symbol", sortValue: (r: any) => r.quote.symbol.ticker, cell: (r: any) => (
                  <div><p className="num font-semibold">{r.quote.symbol.ticker} {r.quote.symbol.is_demo && <Badge tone="demo" className="ml-1">demo</Badge>}</p>
                    <p className="max-w-[220px] truncate text-xs text-muted-foreground">{r.quote.symbol.name}</p></div>) },
                { key: "p", header: "Price", align: "right", sortValue: (r: any) => r.quote.price, cell: (r: any) => <span className="num">{r.quote.available ? money(r.quote.price, true) : "—"}</span> },
                { key: "c", header: "Day", align: "right", sortValue: (r: any) => r.quote.change_pct, cell: (r: any) => (
                  <span className={`num ${toneOf(r.quote.change_pct) === "positive" ? "text-positive" : toneOf(r.quote.change_pct) === "negative" ? "text-negative" : ""}`}>{pct(r.quote.change_pct, 2, true)}</span>) },
                { key: "t", header: "30d trend", hideOnMobile: true, cell: (r: any) => <Sparkline values={r.sparkline} /> },
                { key: "n", header: "Latest news", hideOnMobile: true, cell: (r: any) => r.latest_news ? (
                  <button type="button" className="max-w-[280px] truncate text-left text-xs hover:text-primary" onClick={(e) => { e.stopPropagation(); nav(`/app/news?article=${r.latest_news.id}`); }}>{r.latest_news.title}</button>) : <span className="text-xs text-muted-foreground">—</span> },
                { key: "cr", header: "Credibility", cell: (r: any) => <CredibilityBadge status={r.credibility_status} /> },
                { key: "se", header: "Sentiment", hideOnMobile: true, cell: (r: any) => <SentimentBadge label={r.sentiment?.label} polarity={r.sentiment?.polarity} /> },
                { key: "u", header: "Updated", hideOnMobile: true, cell: (r: any) => <span className="text-xs text-muted-foreground">{r.quote.kind === "delayed" && r.quote.as_of ? `live ${istTime(r.quote.as_of, true)}` : r.quote.trade_date ? date(r.quote.trade_date) : "—"}{r.latest_news ? ` · news ${ago(r.latest_news.first_seen_at)}` : ""}</span> },
                { key: "a", header: "", align: "right", cell: (r: any) => (
                  <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
                    <Button size="icon-sm" variant="ghost" aria-label="Create alert" onClick={() => nav(`/app/alerts?symbol=${r.quote.symbol.id}`)}><BellPlus /></Button>
                    <Button size="icon-sm" variant="ghost" aria-label="Remove" onClick={() => remove.mutate(r.item_id)}><Trash2 /></Button>
                  </div>) },
              ]} />
          )}
        </Card>
      )}

      <Dialog open={creating} onOpenChange={setCreating} title="New watchlist"
        footer={<Button onClick={() => create.mutate()} loading={create.isPending} disabled={!name.trim()}>Create</Button>}>
        <Input autoFocus aria-label="Watchlist name" placeholder="e.g. Infrastructure ideas" value={name} onChange={(e) => setName(e.target.value)} />
      </Dialog>
      <Dialog open={adding} onOpenChange={setAdding} title="Add symbol" description="Search by ticker or company name.">
        <Input autoFocus aria-label="Search" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
        <ul className="mt-3 max-h-72 space-y-1 overflow-y-auto">
          {search.data?.items?.map((s: any) => (
            <li key={s.id} className="flex items-center justify-between rounded-md px-2 py-1.5 hover:bg-muted">
              <span className="text-sm"><span className="num font-semibold">{s.ticker}</span> <span className="text-muted-foreground">{s.name}</span></span>
              <Button size="sm" variant="secondary" onClick={() => add.mutate(s.id)} loading={add.isPending && add.variables === s.id}>Add</Button>
            </li>
          ))}
        </ul>
      </Dialog>
      <ConfirmDialog open={del} onOpenChange={setDel} title="Delete this watchlist?" description="Symbols are not affected." destructive confirmLabel="Delete"
        onConfirm={() => delList.mutate()} loading={delList.isPending} />
    </div>
  );
}
