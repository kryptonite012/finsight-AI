import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CloudDownload, Database, FlaskConical, PlugZap, RefreshCw, ScrollText } from "lucide-react";
import { api } from "@/lib/api";
import { useAction, useSystemStatus } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { ago, date, number } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/form";
import { Badge, ErrorState, LoadingBlock, Notice, StatusBadge } from "@/components/ui/feedback";
import { Dialog } from "@/components/ui/overlay";
import { KV, PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { LiveMarketAdmin } from "./LiveMarketAdmin";

function Logs({ k }: { k: string }) {
  const q = useQuery({ queryKey: ["sources", k, "logs"], queryFn: () => api(`/data-sources/${k}/logs`, { query: { limit: 100 } }) });
  return (
    <DataTable loading={q.isLoading} rows={q.data} rowKey={(r: any) => r.at + r.message} dense columns={[
      { key: "a", header: "Time", cell: (r: any) => <span className="text-xs">{date(r.at, true)}</span> },
      { key: "l", header: "Level", cell: (r: any) => <Badge tone={r.level === "error" ? "negative" : r.level === "warning" ? "warning" : "neutral"}>{r.level}</Badge> },
      { key: "m", header: "Message", cell: (r: any) => <span className="text-xs">{r.message}</span> },
      { key: "r", header: "Records", align: "right", cell: (r: any) => <span className="num text-xs">{r.records}</span> },
      { key: "d", header: "ms", align: "right", cell: (r: any) => <span className="num text-xs">{r.duration_ms}</span> },
    ]} />
  );
}

export default function DataSourcesPage() {
  const { user } = useAuth();
  const sys = useSystemStatus();
  const q = useQuery({ queryKey: ["sources"], queryFn: () => api("/data-sources/status"), refetchInterval: 30000 });
  const universe = useQuery({ queryKey: ["nifty"], queryFn: () => api("/market/universe/nifty50") });
  const [logsFor, setLogsFor] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [imp, setImp] = useState({ provider: "yfinance", tickers: "RELIANCE,TCS,HDFCBANK,INFY,ICICIBANK,NIFTY50", start: "2020-01-01", end: new Date().toISOString().slice(0, 10) });
  const [results, setResults] = useState<Record<string, any>>({});
  const test = useAction((k: string) => api(`/data-sources/${k}/test`, { method: "POST" }), {
    success: (r: any) => (r.ok ? "Connection OK" : "Connection failed — see details"), invalidate: [["sources"]],
  });
  const poll = useAction((k: string) => api(`/data-sources/${k}/poll`, { method: "POST" }), { success: "Polling job queued", invalidate: [["sources"]] });
  const loadDemo = useAction(() => api("/system/demo/load", { method: "POST" }), { success: "Demo dataset load queued", invalidate: [["system-status"]] });
  const runImport = useAction(() => api("/market/import", { method: "POST", body: { provider: imp.provider, tickers: imp.tickers.split(",").map((t) => t.trim()).filter(Boolean), start: imp.start, end: imp.end } }), {
    success: "Historical import queued", onSuccess: () => setImportOpen(false), invalidate: [["sources"]],
  });
  const canAdmin = user?.role === "admin" || user?.role === "analyst";
  if (q.isLoading) return <LoadingBlock rows={8} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const groups = ["demo", "market", "news", "social", "evidence", "upload"];
  return (
    <div className="space-y-4">
      <PageHeader title="Data Sources" description="Every provider with honest connection status, freshness and errors. Secrets are configured server-side only and never shown."
        actions={<>
          {canAdmin && <Button variant="secondary" onClick={() => setImportOpen(true)}><CloudDownload /> Historical import</Button>}
          <Button variant="secondary" onClick={() => loadDemo.mutate()} loading={loadDemo.isPending} disabled={sys.data?.demo_data_loaded && !canAdmin}><FlaskConical /> {sys.data?.demo_data_loaded ? "Reload demo data" : "Load demo data"}</Button>
        </>} />
      {user?.role === "admin" && <LiveMarketAdmin />}
      {sys.data && (
        <Card><CardHeader title="What needs external services" icon={<PlugZap />} /><CardBody>
          <KV items={Object.entries(sys.data.external_requirements) as any} />
        </CardBody></Card>
      )}
      {groups.map((g) => {
        const items = q.data.filter((s: any) => s.category === g);
        if (!items.length) return null;
        return (
          <div key={g}>
            <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">{g}</p>
            <div className="grid gap-3 lg:grid-cols-2">
              {items.map((s: any) => (
                <Card key={s.key}>
                  <CardHeader title={s.name} icon={<Database />} description={s.description}
                    actions={<><StatusBadge status={s.status} />{s.requires_credentials && <Badge tone={s.configured ? "positive" : "neutral"}>{s.configured ? "credentials set" : "needs credentials"}</Badge>}</>} />
                  <CardBody className="space-y-3">
                    <KV items={[
                      ["Cadence", s.cadence], ["Freshness", s.freshness.state === "never" ? "never fetched" : `${s.freshness.state} · ${s.freshness.age_minutes} min`],
                      ["Last success", s.last_success_at ? ago(s.last_success_at) : "—"], ["Last attempt", s.last_attempt_at ? ago(s.last_attempt_at) : "—"],
                      ["Records ingested", number(s.records_ingested)], ["Rate limit", s.rate_limit_info || "—"],
                      ["Consecutive failures", s.consecutive_failures], ["Circuit", s.circuit_open_until ? `open until ${date(s.circuit_open_until, true)}` : "closed"],
                    ]} />
                    {s.last_error && <Notice tone={s.status === "unconfigured" ? "neutral" : "negative"} title={s.status === "unconfigured" ? "Configuration needed" : "Last error"}>{s.last_error}</Notice>}
                    {results[s.key] && <Notice tone={results[s.key].ok ? "positive" : "warning"} title={`Test ${results[s.key].ok ? "passed" : "failed"} (${results[s.key].duration_ms} ms)`}>{results[s.key].message}</Notice>}
                    <p className="text-[11px] text-muted-foreground">{s.terms_note}</p>
                    <div className="flex flex-wrap gap-2">
                      <Button size="sm" variant="secondary" loading={test.isPending && test.variables === s.key}
                        onClick={() => test.mutate(s.key, { onSuccess: (r: any) => setResults((x) => ({ ...x, [s.key]: r })) })}><PlugZap /> Test connection</Button>
                      {canAdmin && (s.capabilities.includes("fetch_news") || s.capabilities.includes("fetch_evidence")) && (
                        <Button size="sm" variant="secondary" onClick={() => poll.mutate(s.key)} disabled={!s.configured}><RefreshCw /> Poll now</Button>)}
                      {canAdmin && s.capabilities.includes("fetch_history") && <Button size="sm" variant="secondary" onClick={() => { setImp({ ...imp, provider: s.key }); setImportOpen(true); }}><CloudDownload /> Import history</Button>}
                      <Button size="sm" variant="ghost" onClick={() => setLogsFor(s.key)}><ScrollText /> Logs</Button>
                    </div>
                  </CardBody>
                </Card>
              ))}
            </div>
          </div>
        );
      })}
      <Dialog open={!!logsFor} onOpenChange={(o) => !o && setLogsFor(null)} title={`Provider log — ${logsFor}`} wide>{logsFor && <Logs k={logsFor} />}</Dialog>
      <Dialog open={importOpen} onOpenChange={setImportOpen} title="Historical import" description="Imports daily bars into the real-data store (never mixed with demo data). Runs as a background job with retries and a circuit breaker."
        footer={<Button onClick={() => runImport.mutate()} loading={runImport.isPending}>Start import</Button>}>
        <div className="space-y-3">
          <Field label="Provider" htmlFor="ip"><Select id="ip" value={imp.provider} onChange={(e) => setImp({ ...imp, provider: e.target.value })}><option value="yfinance">Yahoo Finance (yfinance)</option><option value="alpha_vantage">Alpha Vantage</option></Select></Field>
          <Field label="Tickers (NSE, comma-separated)" htmlFor="it" hint={`Nifty 50 snapshot ${universe.data?.snapshot ?? ""}: ${universe.data?.survivorship_note ?? ""}`}>
            <Input id="it" value={imp.tickers} onChange={(e) => setImp({ ...imp, tickers: e.target.value })} />
          </Field>
          <Button size="sm" variant="ghost" onClick={() => setImp({ ...imp, tickers: [...(universe.data?.constituents ?? []).map((c: any) => c.ticker), "NIFTY50"].join(",") })}>Use all Nifty 50 + index</Button>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Start" htmlFor="is"><Input id="is" type="date" value={imp.start} onChange={(e) => setImp({ ...imp, start: e.target.value })} /></Field>
            <Field label="End" htmlFor="ie"><Input id="ie" type="date" value={imp.end} onChange={(e) => setImp({ ...imp, end: e.target.value })} /></Field>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
