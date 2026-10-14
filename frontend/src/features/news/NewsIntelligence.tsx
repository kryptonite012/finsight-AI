import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download, Filter, Newspaper, RotateCcw, Search, X } from "lucide-react";
import { api, download, errorMessage } from "@/lib/api";
import { date, titleCase } from "@/lib/format";
import { toast } from "sonner";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox, Field, Input, Select } from "@/components/ui/form";
import { Badge, CredibilityBadge, EmptyState, ErrorState, SentimentBadge } from "@/components/ui/feedback";
import { Dialog } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { ArticleDetail } from "./ArticleDetail";
import { SymbolPicker } from "@/components/market/SymbolPicker";
import { useSymbol } from "@/lib/market";
import type { NewsRow, Paginated } from "@/lib/types";

const FILTER_KEYS = ["q", "symbol_id", "publisher", "date_from", "date_to", "cred_min", "cred_max", "sentiment", "status", "evidence_status", "demo", "duplicates", "saved_only", "sort"];

export default function NewsIntelligence() {
  const [sp, setSp] = useSearchParams();
  const [page, setPage] = useState(1);
  const [showFilters, setShowFilters] = useState(true);
  const filters = useMemo(() => {
    const f: Record<string, string> = {};
    for (const k of FILTER_KEYS) if (sp.get(k)) f[k] = sp.get(k)!;
    if (sp.get("symbol")) f.symbol_id = sp.get("symbol")!;
    if (!f.duplicates) f.duplicates = "hide";
    return f;
  }, [sp]);
  const setF = (k: string, v: string) => {
    const n = new URLSearchParams(sp);
    if (v) n.set(k, v);
    else n.delete(k);
    if (k === "symbol_id") n.delete("symbol");
    n.delete("article");
    setSp(n, { replace: true });
    setPage(1);
  };
  const articleId = Number(sp.get("article")) || null;
  const selectedSym = useSymbol(filters.symbol_id ? Number(filters.symbol_id) : null);
  const pubs = useQuery({ queryKey: ["news", "publishers"], queryFn: () => api("/news/publishers") });
  const news = useQuery<Paginated<NewsRow>>({
    queryKey: ["news", "list", filters, page],
    queryFn: () => api("/news", { query: { ...filters, page, page_size: 25 } }),
    placeholderData: keepPreviousData,
  });
  const openArticle = (id: number | null) => {
    const n = new URLSearchParams(sp);
    if (id) n.set("article", String(id));
    else n.delete("article");
    setSp(n);
  };
  const exportAs = async (format: "csv" | "json") => {
    try {
      await download("/news/export", { ...filters, format }, `finsight_news.${format}`);
      toast.success(`Exported ${format.toUpperCase()}`);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <div className="space-y-4">
      <PageHeader title="News Intelligence" description="Searchable feed with credibility, evidence and sentiment shown as separate signals. Click an article for the full evidence trail."
        actions={<>
          <Button variant="secondary" onClick={() => setShowFilters((s) => !s)}><Filter /> {showFilters ? "Hide" : "Show"} filters</Button>
          <Button variant="secondary" onClick={() => exportAs("csv")}><Download /> CSV</Button>
          <Button variant="secondary" onClick={() => exportAs("json")}><Download /> JSON</Button>
        </>} />

      {showFilters && (
        <Card className="p-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
            <Field label="Search" htmlFor="nq" className="sm:col-span-2">
              <div className="relative"><Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
                <Input id="nq" className="pl-8" placeholder="Headline or body text" defaultValue={filters.q ?? ""} onKeyDown={(e) => e.key === "Enter" && setF("q", (e.target as HTMLInputElement).value)} onBlur={(e) => setF("q", e.target.value)} /></div>
            </Field>
            <Field label="Company / ticker" htmlFor="nsym">
              <div className="flex gap-1">
                <SymbolPicker id="nsym" className="flex-1" value={selectedSym.data ?? null} onChange={(s) => setF("symbol_id", String(s.id))} placeholder="All companies" />
                {filters.symbol_id && <Button variant="ghost" size="icon" aria-label="Clear company filter" onClick={() => setF("symbol_id", "")}><X /></Button>}
              </div>
            </Field>
            <Field label="Publisher" htmlFor="npub">
              <Select id="npub" value={filters.publisher ?? ""} onChange={(e) => setF("publisher", e.target.value)}>
                <option value="">All publishers</option>
                {pubs.data?.map((p: any) => <option key={p.publisher} value={p.publisher}>{p.publisher} ({p.count})</option>)}
              </Select>
            </Field>
            <Field label="From" htmlFor="nfrom"><Input id="nfrom" type="date" value={filters.date_from ?? ""} onChange={(e) => setF("date_from", e.target.value)} /></Field>
            <Field label="To" htmlFor="nto"><Input id="nto" type="date" value={filters.date_to ?? ""} onChange={(e) => setF("date_to", e.target.value)} /></Field>
            <Field label="Credibility status" htmlFor="nst">
              <Select id="nst" value={filters.status ?? ""} onChange={(e) => setF("status", e.target.value)}>
                <option value="">Any</option>{["verified", "likely_credible", "unverified", "suspect", "contradicted"].map((s) => <option key={s} value={s}>{titleCase(s)}</option>)}
              </Select>
            </Field>
            <Field label="Evidence" htmlFor="nev">
              <Select id="nev" value={filters.evidence_status ?? ""} onChange={(e) => setF("evidence_status", e.target.value)}>
                <option value="">Any</option>{["supported", "contradicted", "conflicting", "insufficient_evidence", "verification_unavailable"].map((s) => <option key={s} value={s}>{titleCase(s)}</option>)}
              </Select>
            </Field>
            <Field label="Sentiment" htmlFor="nse">
              <Select id="nse" value={filters.sentiment ?? ""} onChange={(e) => setF("sentiment", e.target.value)}>
                <option value="">Any</option><option value="positive">Positive</option><option value="neutral">Neutral</option><option value="negative">Negative</option>
              </Select>
            </Field>
            <Field label="Model credibility %" htmlFor="ncmin">
              <div className="flex gap-1">
                <Input id="ncmin" type="number" min={0} max={100} placeholder="min" value={filters.cred_min ?? ""} onChange={(e) => setF("cred_min", e.target.value)} />
                <Input aria-label="max credibility" type="number" min={0} max={100} placeholder="max" value={filters.cred_max ?? ""} onChange={(e) => setF("cred_max", e.target.value)} />
              </div>
            </Field>
            <Field label="Duplicates" htmlFor="ndup">
              <Select id="ndup" value={filters.duplicates} onChange={(e) => setF("duplicates", e.target.value)}>
                <option value="hide">Hide copies</option><option value="include">Include</option><option value="only">Only copies</option>
              </Select>
            </Field>
            <Field label="Sort" htmlFor="nsort">
              <Select id="nsort" value={filters.sort ?? "newest"} onChange={(e) => setF("sort", e.target.value)}>
                <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="credibility_asc">Least credible</option><option value="credibility_desc">Most credible</option>
              </Select>
            </Field>
            <div className="flex items-end gap-3 pb-1">
              <Checkbox id="nsaved" label="Saved only" checked={filters.saved_only === "true"} onChange={(v) => setF("saved_only", v ? "true" : "")} />
              <Button size="sm" variant="ghost" onClick={() => { setSp(new URLSearchParams(), { replace: true }); setPage(1); }}><RotateCcw /> Reset</Button>
            </div>
          </div>
        </Card>
      )}

      <Card>
        {news.error ? <ErrorState error={news.error} onRetry={() => news.refetch()} /> : (
          <DataTable loading={news.isLoading} rows={news.data?.items} rowKey={(r) => r.id} onRowClick={(r) => openArticle(r.id)} selectedKey={articleId}
            empty={<EmptyState icon={<Newspaper />} title="No articles match" description="Adjust filters or load data from Data Sources." />}
            page={news.data ? { page, pages: news.data.pages, total: news.data.total, onPage: setPage } : undefined}
            columns={[
              { key: "t", header: "Headline", cell: (r) => (
                <div className="max-w-xl">
                  <p className="line-clamp-2 text-sm font-medium">{r.title}</p>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">{r.publisher} {r.cluster_size > 1 && <Badge tone="warning" className="ml-1">{r.cluster_size}× syndicated</Badge>} {r.is_demo && <Badge tone="demo" className="ml-1">demo</Badge>}</p>
                </div>) },
              { key: "k", header: "Tickers", hideOnMobile: true, cell: (r) => <span className="num text-xs">{r.tickers.join(", ") || "—"}</span> },
              { key: "c", header: "Credibility", sortValue: (r) => r.credibility?.predicted ?? null, cell: (r) => (
                <div className="space-y-1"><CredibilityBadge status={r.credibility?.status} />
                  {r.credibility?.score != null && <p className="num text-[11px] text-muted-foreground">{r.credibility.score}/100</p>}</div>) },
              { key: "s", header: "Sentiment", cell: (r) => <SentimentBadge label={r.sentiment?.label} polarity={r.sentiment?.polarity} /> },
              { key: "f", header: "First seen", hideOnMobile: true, sortValue: (r) => r.first_seen_at, cell: (r) => <span className="text-xs text-muted-foreground">{date(r.first_seen_at, true)}</span> },
            ]} />
        )}
      </Card>

      <Dialog side open={!!articleId} onOpenChange={(o) => !o && openArticle(null)} title="Article analysis" description="Credibility, evidence, sentiment and provenance">
        {articleId && <ArticleDetail id={articleId} />}
      </Dialog>
    </div>
  );
}
