import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useDropzone } from "react-dropzone";
import { Download, FileSpreadsheet, Play, Settings2, UploadCloud, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { api, download, errorMessage } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useLiveJob } from "@/lib/events";
import { date, number, titleCase } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, DemoBadge, EmptyState, ErrorState, LoadingBlock, Notice, Progress, StatusBadge } from "@/components/ui/feedback";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { PageHeader, Stat } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { BarSeriesChart, LineSeriesChart } from "@/components/charts";
import { cn } from "@/lib/utils";

const TARGETS = ["", "date", "ticker", "open", "high", "low", "close", "adj_close", "volume", "currency", "title", "body", "published_at", "publisher", "url", "label"];

function Upload({ onUploaded }: { onUploaded: (id: number) => void }) {
  const [kind, setKind] = useState("");
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const onDrop = async (files: File[]) => {
    const f = files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    if (kind) fd.append("kind", kind);
    setBusy(true);
    try {
      const r = await api("/datasets/upload", { method: "POST", form: fd });
      toast.success(`Uploaded ${r.dataset.name} (${r.dataset.rows} rows, detected ${r.dataset.kind})`);
      qc.invalidateQueries({ queryKey: ["datasets"] });
      onUploaded(r.dataset.id);
    } catch (e) {
      toast.error("Upload rejected", { description: errorMessage(e) });
    } finally {
      setBusy(false);
    }
  };
  const { getRootProps, getInputProps, isDragActive, fileRejections } = useDropzone({
    onDrop, multiple: false, maxSize: 20 * 1024 * 1024, accept: { "text/csv": [".csv"], "text/plain": [".txt", ".tsv"] },
  });
  return (
    <div className="space-y-3">
      <div {...getRootProps()} className={cn("flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed p-6 text-center transition-colors",
        isDragActive ? "border-primary bg-primary/5" : "border-border hover:border-primary/50")}>
        <input {...getInputProps()} aria-label="Upload CSV" />
        <UploadCloud className="size-7 text-primary" />
        <p className="text-sm font-medium">{busy ? "Uploading & validating…" : isDragActive ? "Drop the file" : "Drag a CSV here, or click to browse"}</p>
        <p className="text-xs text-muted-foreground">OHLCV, news or labelled-news CSV · max 20 MB · parsed safely as text</p>
      </div>
      {fileRejections.length > 0 && <p className="text-xs text-negative">{fileRejections[0].errors[0].message}</p>}
      <Field label="Dataset kind (auto-detected if empty)" htmlFor="dk">
        <Select id="dk" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Auto-detect</option><option value="ohlcv">OHLCV prices</option><option value="news">News</option><option value="labeled_news">Labelled news (training)</option><option value="evidence">Evidence documents</option>
        </Select>
      </Field>
    </div>
  );
}

function RulesForm({ value, onChange }: { value: any; onChange: (v: any) => void }) {
  const set = (k: string, v: any) => onChange({ ...value, [k]: v });
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Field label="Cleaning layer" htmlFor="r0" className="sm:col-span-2" hint="Generic = mean imputation + z-score clipping of returns (the paper's H3 / A7 comparison arm); it ignores trading calendars, corporate actions and announcements">
        <Select id="r0" value={value.mode ?? "finance"} onChange={(e) => set("mode", e.target.value)}>
          <option value="finance">Finance-aware (recommended)</option><option value="generic">Generic (comparison baseline)</option>
        </Select>
      </Field>
      <Field label="Missing price fields" htmlFor="r1" hint="Missing sessions are never filled">
        <Select id="r1" value={value.missing_price_strategy} onChange={(e) => set("missing_price_strategy", e.target.value)}>
          <option value="flag">Flag only</option><option value="ffill_limited">Forward-fill within observed session</option><option value="drop_row">Drop rows without close</option>
        </Select>
      </Field>
      <Field label="Missing volume" htmlFor="r2">
        <Select id="r2" value={value.volume_missing_strategy} onChange={(e) => set("volume_missing_strategy", e.target.value)}>
          <option value="flag">Flag only</option><option value="median">Per-ticker median (marked imputed)</option>
        </Select>
      </Field>
      <Field label="Outlier threshold (robust σ)" htmlFor="r3"><Input id="r3" type="number" step="0.5" min={2} max={20} value={value.hampel_sigmas} onChange={(e) => set("hampel_sigmas", Number(e.target.value))} /></Field>
      <Field label="Extreme return flag (|r| ≥)" htmlFor="r4"><Input id="r4" type="number" step="0.01" min={0.01} max={2} value={value.extreme_return_threshold} onChange={(e) => set("extreme_return_threshold", Number(e.target.value))} /></Field>
      <Field label="Date order for ambiguous dates" htmlFor="r5">
        <Select id="r5" value={value.dayfirst ? "1" : "0"} onChange={(e) => set("dayfirst", e.target.value === "1")}><option value="1">Day first (DD/MM)</option><option value="0">Month first (MM/DD)</option></Select>
      </Field>
      <Field label="Stale run length" htmlFor="r6"><Input id="r6" type="number" min={2} max={50} value={value.stale_run_length} onChange={(e) => set("stale_run_length", Number(e.target.value))} /></Field>
      <div className="flex flex-col gap-2 sm:col-span-2">
        <Checkbox id="r7" label="Repair bad ticks that immediately revert (original kept in audit)" checked={value.repair_bad_ticks} onChange={(v) => set("repair_bad_ticks", v)} />
        <Checkbox id="r8" label="Repair impossible OHLC envelopes" checked={value.fix_ohlc} onChange={(v) => set("fix_ohlc", v)} />
        <Checkbox id="r9" label="Detect missing trading sessions" checked={value.detect_missing_sessions} onChange={(v) => set("detect_missing_sessions", v)} />
      </div>
      <Field label="Corporate actions (JSON list)" htmlFor="r10" className="sm:col-span-2" hint='e.g. [{"ticker":"HIMALAYAAUTO","ex_date":"2023-06-15","ratio":2}] — without this, splits are only flagged'>
        <Textarea id="r10" rows={2} className="num text-xs" value={JSON.stringify(value.corporate_actions ?? [])}
          onChange={(e) => { try { set("corporate_actions", JSON.parse(e.target.value || "[]")); } catch { /* keep typing */ } }} />
      </Field>
      <Field label="Exchange holidays (comma-separated ISO dates)" htmlFor="r11" className="sm:col-span-2">
        <Input id="r11" className="num text-xs" value={(value.holidays ?? []).join(",")} onChange={(e) => set("holidays", e.target.value.split(",").map((x) => x.trim()).filter(Boolean))} />
      </Field>
    </div>
  );
}

function Results({ jobId }: { jobId: number }) {
  const [auditPage, setAuditPage] = useState(1);
  const [issue, setIssue] = useState("");
  const [action, setAction] = useState("");
  const [which, setWhich] = useState<"cleaned" | "validated">("cleaned");
  const j = useQuery({ queryKey: ["cleaning", jobId], queryFn: () => api(`/cleaning/jobs/${jobId}`),
    refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 2000 : false) });
  const live = useLiveJob(j.data?.job_id);
  const audit = useQuery({ queryKey: ["cleaning", jobId, "audit", auditPage, issue, action], enabled: j.data?.status === "succeeded",
    queryFn: () => api(`/cleaning/jobs/${jobId}/audit`, { query: { page: auditPage, page_size: 25, issue, action } }) });
  const prev = useQuery({ queryKey: ["cleaning", jobId, "preview", which], enabled: j.data?.status === "succeeded",
    queryFn: () => api(`/cleaning/jobs/${jobId}/preview`, { query: { which, limit: 100 } }) });
  if (j.isLoading) return <LoadingBlock rows={6} />;
  if (j.error) return <ErrorState error={j.error} />;
  const c = j.data;
  if (c.status === "queued" || c.status === "running") {
    return (
      <Card><CardBody className="space-y-3">
        <div className="flex justify-between text-sm"><span>Cleaning job #{c.id} · {c.dataset_name}</span><StatusBadge status={live?.status ?? c.status} /></div>
        <Progress value={live?.progress ?? 0} />
        <p className="text-xs text-muted-foreground">{live?.stage ?? "Queued — waiting for a worker"}</p>
      </CardBody></Card>
    );
  }
  if (c.status === "failed") return <Card><ErrorState error={new Error(c.error ?? "Cleaning failed")} /></Card>;
  const s = c.summary;
  const cq = Object.entries(c.column_quality ?? {}) as [string, any][];
  const heat = c.charts?.missing_heatmap;
  const ba = c.charts?.before_after;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">Job #{c.id} · {c.dataset_name} · {c.pipeline_version} · {s.processing_ms} ms</p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" onClick={() => download(`/cleaning/jobs/${c.id}/download`, { which: "cleaned" })}><Download /> Cleaned CSV</Button>
          <Button size="sm" variant="secondary" onClick={() => download(`/cleaning/jobs/${c.id}/download`, { which: "validated" })}><Download /> Validated CSV</Button>
          <Button size="sm" onClick={() => download(`/cleaning/jobs/${c.id}/report`)}><Download /> Audit report</Button>
        </div>
      </div>
      {s.warnings?.length > 0 && <Notice tone="warning" title="Validation warnings">{s.warnings.join(" · ")}</Notice>}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
        <Stat label="Records ingested" value={number(s.records_ingested)} />
        <Stat label="Rejected rows" value={number(s.rows_rejected)} sub={`${s.invalid_records} invalid`} />
        <Stat label="Values corrected" value={number(s.values_corrected)} help="Cleaned copy differs from the original value" />
        <Stat label="Flagged only" value={number(s.values_flagged_only)} help="Detected but deliberately NOT changed" />
        <Stat label="Duplicates merged" value={number(s.duplicates_merged)} sub={s.near_duplicates_flagged !== undefined ? `${s.near_duplicates_flagged} near-duplicates` : `${s.conflicting_duplicates_rejected ?? 0} conflicting`} />
        <Stat label="Quality score" value={`${s.quality_score_before ?? "—"} → ${s.quality_score_after ?? "—"}`} tone={(s.quality_improvement ?? 0) > 0 ? "positive" : "neutral"} sub={`Outliers: ${s.outliers_flagged} flagged / ${s.outliers_repaired} repaired`} />
      </div>
      {s.downstream && (
        <Notice tone="info" title="Downstream effect (proxy)">
          {s.downstream.metric}: before {s.downstream.before?.toFixed(3) ?? "n/a"} → after {s.downstream.after?.toFixed(3) ?? "n/a"}. {s.downstream.note}
        </Notice>
      )}
      <Tabs defaultValue="charts">
        <TabsList>
          <TabsTrigger value="charts">Charts</TabsTrigger><TabsTrigger value="columns">Column quality</TabsTrigger>
          <TabsTrigger value="audit">Audit trail</TabsTrigger><TabsTrigger value="preview">Data preview</TabsTrigger>
        </TabsList>
        <TabsContent value="charts">
          <div className="grid gap-4 lg:grid-cols-2">
            {ba?.points?.length > 0 && (
              <Card className="lg:col-span-2"><CardHeader title={`Before vs after — ${ba.ticker}`} description="Close price; differences are corrected values (originals preserved in the audit trail)" />
                <CardBody><LineSeriesChart data={ba.points} format={(v) => v.toFixed(1)} series={[{ key: "before", label: "Validated (original)", color: "#d95926", dashed: true }, { key: "after", label: "Cleaned", color: "#3987e5" }]} /></CardBody></Card>
            )}
            {c.charts?.return_hist_before?.length > 0 && (
              <>
                <Card><CardHeader title="Return distribution — before" description="Clipped to ±50%" /><CardBody>
                  <BarSeriesChart data={c.charts.return_hist_before} xKey="x" yKey="count" label="Count" color="#d95926" /></CardBody></Card>
                <Card><CardHeader title="Return distribution — after" /><CardBody>
                  <BarSeriesChart data={c.charts.return_hist_after} xKey="x" yKey="count" label="Count" /></CardBody></Card>
              </>
            )}
            {heat?.rows?.length > 0 && (
              <Card className="lg:col-span-2"><CardHeader title="Missing-value heatmap" description="Share of missing values per column per row block (validated copy)" />
                <CardBody className="overflow-x-auto">
                  <table className="num text-[10px]"><thead><tr><th className="pr-2 text-left font-normal text-muted-foreground">rows</th>{heat.columns.map((col: string) => <th key={col} className="px-1 font-normal text-muted-foreground">{col}</th>)}</tr></thead>
                    <tbody>{heat.rows.map((r: any) => (
                      <tr key={r.label}><td className="pr-2 text-muted-foreground">{r.label}</td>
                        {r.values.map((v: number, i: number) => <td key={i} title={`${(v * 100).toFixed(0)}% missing`} className="h-4 w-12 rounded-sm" style={{ background: v > 0 ? `rgba(217,89,38,${0.15 + 0.85 * v})` : "hsl(var(--muted))" }} />)}</tr>))}
                    </tbody></table>
                </CardBody></Card>
            )}
          </div>
        </TabsContent>
        <TabsContent value="columns">
          <Card><DataTable rows={cq} rowKey={(r) => r[0]} columns={[
            { key: "c", header: "Column", cell: (r) => <span className="num">{r[0]}</span> },
            { key: "mb", header: "Missing before", align: "right", cell: (r) => <span className="num">{r[1].missing_before}</span> },
            { key: "ma", header: "Missing after", align: "right", cell: (r) => <span className="num">{r[1].missing_after}</span> },
            { key: "i", header: "Issues", align: "right", cell: (r) => <span className="num">{r[1].issues}</span> },
            { key: "u", header: "Unresolved flags", align: "right", cell: (r) => <span className="num">{r[1].unresolved_flags}</span> },
            { key: "s", header: "Score before → after", align: "right", sortValue: (r) => r[1].score_after, cell: (r) => <span className="num">{r[1].score_before} → {r[1].score_after}</span> },
          ]} /></Card>
        </TabsContent>
        <TabsContent value="audit">
          <Card>
            <CardHeader title="Audit records" description="flagged = detected only · corrected = value changed (original kept) · rejected = excluded · merged = duplicate collapsed"
              actions={<>
                <Select aria-label="Issue filter" value={issue} onChange={(e) => { setIssue(e.target.value); setAuditPage(1); }} className="w-52">
                  <option value="">All issues</option>{Object.keys(s.issue_counts ?? {}).map((k) => <option key={k} value={k}>{titleCase(k)}</option>)}
                </Select>
                <Select aria-label="Action filter" value={action} onChange={(e) => { setAction(e.target.value); setAuditPage(1); }} className="w-36">
                  <option value="">All actions</option><option value="flagged">Flagged</option><option value="corrected">Corrected</option><option value="rejected">Rejected</option><option value="merged">Merged</option>
                </Select>
              </>} />
            <DataTable loading={audit.isLoading} rows={audit.data?.items} rowKey={(r: any) => r.id} dense
              page={audit.data ? { page: auditPage, pages: audit.data.pages, total: audit.data.total, onPage: setAuditPage } : undefined}
              columns={[
                { key: "r", header: "Row", cell: (r: any) => <span className="num text-xs">{r.row_index ?? "—"}</span> },
                { key: "k", header: "Key", cell: (r: any) => <span className="num text-xs">{r.row_key}</span> },
                { key: "c", header: "Column", cell: (r: any) => <span className="num text-xs">{r.column}</span> },
                { key: "i", header: "Issue", cell: (r: any) => <Badge tone={r.severity === "error" ? "negative" : r.severity === "warning" ? "warning" : "neutral"}>{titleCase(r.issue)}</Badge> },
                { key: "a", header: "Action", cell: (r: any) => <Badge tone={r.action === "corrected" ? "info" : r.action === "rejected" ? "negative" : "neutral"}>{r.action}</Badge> },
                { key: "o", header: "Original → corrected", cell: (r: any) => <span className="num text-xs">{r.original_value ?? "—"}{r.corrected_value != null ? ` → ${r.corrected_value}` : ""}</span> },
                { key: "m", header: "Method · reason", cell: (r: any) => <span className="text-xs text-muted-foreground">{r.method} · {r.reason}</span> },
              ]} />
          </Card>
        </TabsContent>
        <TabsContent value="preview">
          <Card>
            <CardHeader title="Data preview (first 100 rows)" actions={
              <Select aria-label="Which copy" value={which} onChange={(e) => setWhich(e.target.value as any)} className="w-40"><option value="cleaned">Cleaned</option><option value="validated">Validated</option></Select>} />
            {prev.isLoading ? <LoadingBlock /> : (
              <DataTable dense maxHeight="460px" rows={(prev.data?.rows ?? []).map((r: any, i: number) => ({ ...r, __i: i }))} rowKey={(r: any) => r.__i}
                columns={(prev.data?.columns ?? []).map((col: string) => ({ key: col, header: col, cell: (r: any) => <span className={cn("num text-xs", col === "quality_flags" && r[col] && "text-warning")}>{r[col]}</span> }))} />
            )}
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function DataQualityCenter() {
  const [sp, setSp] = useSearchParams();
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api("/datasets", { query: { page_size: 100 } }) });
  const jobs = useQuery({ queryKey: ["cleaning", "list"], queryFn: () => api("/cleaning/jobs", { query: { page_size: 50 } }) });
  const defaults = useQuery({ queryKey: ["cleaning", "defaults"], queryFn: () => api("/cleaning/rules/defaults") });
  const [dsId, setDsId] = useState<number | null>(null);
  const [rules, setRules] = useState<any>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [importToMarket, setImport] = useState(false);
  const jobId = Number(sp.get("job")) || null;
  useEffect(() => { if (defaults.data && !rules) setRules(defaults.data.defaults); }, [defaults.data, rules]);
  useEffect(() => { if (!dsId && datasets.data?.items?.length) setDsId(datasets.data.items[datasets.data.items.length - 1].id); }, [datasets.data, dsId]);
  const ds = useMemo(() => datasets.data?.items?.find((d: any) => d.id === dsId), [datasets.data, dsId]);
  useEffect(() => { setMapping(ds?.column_mapping ?? {}); }, [ds]);
  const preview = useQuery({ queryKey: ["datasets", dsId, "preview"], queryFn: () => api(`/datasets/${dsId}/preview`, { query: { limit: 20 } }), enabled: !!dsId });
  const run = useAction(() => api("/cleaning/jobs", { method: "POST", body: { dataset_id: dsId, rules, column_mapping: Object.keys(mapping).length ? mapping : null, import_to_market: importToMarket } }), {
    success: "Cleaning job started", invalidate: [["cleaning", "list"]], onSuccess: (r: any) => setSp({ job: String(r.resource_id) }),
  });

  if (datasets.isLoading || defaults.isLoading) return <LoadingBlock rows={10} />;
  if (datasets.error) return <ErrorState error={datasets.error} onRetry={() => datasets.refetch()} />;

  return (
    <div className="space-y-4">
      <PageHeader title="Data Quality Center" description="Finance-aware validation and cleaning with a complete audit trail. Raw files are never modified." />
      <div className="grid gap-4 xl:grid-cols-[380px_1fr]">
        <div className="space-y-4">
          <Card><CardHeader title="Upload dataset" icon={<UploadCloud />} /><CardBody><Upload onUploaded={(id) => setDsId(id)} /></CardBody></Card>
          <Card>
            <CardHeader title="Datasets" icon={<FileSpreadsheet />} />
            <ul className="max-h-72 divide-y overflow-y-auto">
              {datasets.data.items.map((d: any) => (
                <li key={d.id}>
                  <button type="button" onClick={() => setDsId(d.id)} className={cn("w-full px-4 py-2.5 text-left hover:bg-muted/40", dsId === d.id && "bg-primary/5")}>
                    <p className="flex items-center gap-2 text-sm font-medium">{d.name} {d.is_demo && <Badge tone="demo">demo</Badge>}</p>
                    <p className="text-[11px] text-muted-foreground">{d.kind} · {number(d.rows)} rows · {d.owned ? "yours" : "sample"} · {date(d.created_at)}</p>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          <Card>
            <CardHeader title="Processing history" />
            <ul className="max-h-72 divide-y overflow-y-auto">
              {(jobs.data?.items ?? []).length === 0 && <li className="px-4 py-4 text-sm text-muted-foreground">No cleaning jobs yet.</li>}
              {(jobs.data?.items ?? []).map((j: any) => (
                <li key={j.id}>
                  <button type="button" onClick={() => setSp({ job: String(j.id) })} className={cn("flex w-full items-center justify-between gap-2 px-4 py-2 text-left hover:bg-muted/40", jobId === j.id && "bg-primary/5")}>
                    <span className="truncate text-sm">#{j.id} {j.dataset_name}</span><StatusBadge status={j.status} />
                  </button>
                </li>
              ))}
            </ul>
          </Card>
        </div>

        <div className="space-y-4">
          {ds ? (
            <Card>
              <CardHeader title={<span className="flex items-center gap-2">{ds.name} {ds.is_demo && <DemoBadge />}</span>} description={`${ds.kind} · ${number(ds.rows)} rows · sha256 ${ds.sha256.slice(0, 12)}… ${ds.description ? "· " + ds.description : ""}`}
                actions={<Button onClick={() => run.mutate()} loading={run.isPending}><Play /> Run cleaning</Button>} />
              <CardBody>
                <Tabs defaultValue="raw">
                  <TabsList><TabsTrigger value="raw">Raw preview</TabsTrigger><TabsTrigger value="map">Column mapping</TabsTrigger><TabsTrigger value="rules">Cleaning rules</TabsTrigger></TabsList>
                  <TabsContent value="raw">
                    {preview.isLoading ? <LoadingBlock /> : preview.error ? <ErrorState error={preview.error} compact /> : (
                      <DataTable dense maxHeight="320px" rows={preview.data.rows.map((r: any, i: number) => ({ ...r, __i: i }))} rowKey={(r: any) => r.__i}
                        columns={preview.data.columns.map((col: string) => ({ key: col, header: col, cell: (r: any) => <span className="num text-xs">{String(r[col] ?? "")}</span> }))} />
                    )}
                  </TabsContent>
                  <TabsContent value="map">
                    <p className="mb-3 text-xs text-muted-foreground">Map source columns to canonical fields. Common names (Date, Symbol, Adj Close, Headline…) are recognised automatically.</p>
                    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                      {ds.columns.map((col: string) => (
                        <Field key={col} label={col} htmlFor={`m-${col}`}>
                          <Select id={`m-${col}`} value={mapping[col] ?? ""} onChange={(e) => setMapping({ ...mapping, [col]: e.target.value })}>
                            {TARGETS.map((t) => <option key={t} value={t}>{t || "(auto / ignore)"}</option>)}
                          </Select>
                        </Field>
                      ))}
                    </div>
                  </TabsContent>
                  <TabsContent value="rules">
                    {rules && <RulesForm value={rules} onChange={setRules} />}
                    {ds.kind === "ohlcv" && <div className="mt-3"><Checkbox id="imp" label="After cleaning, import into your private market data (exchange USER) for backtests" checked={importToMarket} onChange={setImport} /></div>}
                    <p className="mt-3 flex items-center gap-1 text-[11px] text-muted-foreground"><Settings2 className="size-3" /> Rules are validated server-side and stored with the job for reproducibility.</p>
                  </TabsContent>
                </Tabs>
              </CardBody>
            </Card>
          ) : <Card><EmptyState icon={<Wand2 />} title="Select or upload a dataset" /></Card>}
          {jobId ? <Results jobId={jobId} /> : <Card><EmptyState icon={<Wand2 />} title="No cleaning job selected" description="Run the cleaning pipeline to see corrections, flags, charts and the audit trail." /></Card>}
        </div>
      </div>
    </div>
  );
}
