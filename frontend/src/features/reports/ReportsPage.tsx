import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Download, FileText, Plus, Target, Trash2 } from "lucide-react";
import { api, download, errorMessage } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { date, fixed, pct } from "@/lib/format";
import { toast } from "sonner";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock, Notice } from "@/components/ui/feedback";
import { ConfirmDialog, Dialog } from "@/components/ui/overlay";
import { KV, PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { cn } from "@/lib/utils";
import { PaperSection4 } from "./PaperSection4";

const CLASS_TONE: Record<string, any> = { synthetic: "demo", real: "positive", user: "info", mixed: "warning", none: "neutral" };

function ReportView({ id }: { id: number }) {
  const q = useQuery({ queryKey: ["reports", id], queryFn: () => api(`/reports/${id}`) });
  const get = async (format: string) => {
    try {
      await download(`/reports/${id}/download`, { format });
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  if (q.isLoading) return <LoadingBlock rows={10} />;
  if (q.error) return <ErrorState error={q.error} />;
  const r = q.data;
  const s = r.content.sections;
  const b = s.backtest;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={CLASS_TONE[r.data_classification]}>{r.data_classification.toUpperCase()} DATA</Badge>
        <span className="text-xs text-muted-foreground">Generated {date(r.created_at, true)} · pipeline {r.content.pipeline_version}</span>
        <div className="ml-auto flex gap-2">
          <Button size="sm" onClick={() => get("pdf")} disabled={!r.has_pdf}><Download /> PDF</Button>
          <Button size="sm" variant="secondary" onClick={() => get("json")}><Download /> JSON</Button>
          <Button size="sm" variant="secondary" onClick={() => get("csv")}><Download /> CSV</Button>
        </div>
      </div>
      {r.data_classification === "synthetic" && <Notice tone="demo">This report is based on SYNTHETIC demonstration data. It shows pipeline mechanics and must not be presented as real-world evidence.</Notice>}
      <section>
        <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold"><Target className="size-4 text-primary" /> Research targets</h3>
        <ul className="space-y-1.5 text-sm">{s.research_targets.map((t: any) => (
          <li key={t.target} className="flex flex-wrap items-center gap-2"><Badge tone={t.status === "Met" ? "positive" : t.status === "Not met" ? "negative" : "neutral"}>{t.status}</Badge>{t.target}
            {t.missing_dependency && <span className="text-xs text-muted-foreground">— {t.missing_dependency}</span>}</li>))}</ul>
      </section>
      {b && (
        <section>
          <h3 className="mb-2 text-sm font-semibold">Baseline comparison — backtest #{b.id} ({b.data_classification})</h3>
          <DataTable dense rows={Object.entries(b.metrics ?? {})} rowKey={(x: any) => x[0]} columns={[
            { key: "s", header: "Strategy", cell: (x: any) => <span className="text-xs">{b.labels?.[x[0]] ?? x[0]}</span> },
            { key: "sh", header: "Sharpe [CI]", align: "right", cell: (x: any) => <span className="num text-xs">{fixed(x[1].sharpe)} {x[1].ci?.sharpe?.[0] != null && `[${fixed(x[1].ci.sharpe[0])}, ${fixed(x[1].ci.sharpe[1])}]`}</span> },
            { key: "ar", header: "Ann. return", align: "right", cell: (x: any) => <span className="num text-xs">{pct(x[1].annualized_return, 1)}</span> },
            { key: "dd", header: "Max DD", align: "right", cell: (x: any) => <span className="num text-xs">{pct(x[1].max_drawdown, 1)}</span> },
            { key: "c", header: "Costs", align: "right", cell: (x: any) => <span className="num text-xs">{fixed(x[1].total_costs, 0)}</span> },
            { key: "dsr", header: "DSR", align: "right", cell: (x: any) => <span className="num text-xs">{fixed(b.statistics?.dsr?.[x[0]]?.dsr, 3)}</span> },
          ]} />
        </section>
      )}
      {s.cleaning && <section><h3 className="mb-2 text-sm font-semibold">Cleaning summary — {s.cleaning.dataset}</h3>
        <KV items={Object.entries(s.cleaning.summary).filter(([, v]) => typeof v !== "object").slice(0, 16).map(([k, v]) => [k.replace(/_/g, " "), String(v)]) as any} /></section>}
      <section><h3 className="mb-2 text-sm font-semibold">Credibility</h3>
        <KV items={[["Status counts", JSON.stringify(s.credibility.status_counts)], ["Evidence counts", JSON.stringify(s.credibility.evidence_status_counts)],
          ["Active model", s.credibility.active_model ? `${s.credibility.active_model.name} ${s.credibility.active_model.version}` : s.credibility.fallback_model],
          ["Sentiment model", `${s.sentiment.model.name}${s.sentiment.model.is_fallback ? " (fallback)" : ""}`]]} /></section>
      <section><h3 className="mb-2 text-sm font-semibold">Methodology</h3><KV cols={1} items={Object.entries(s.portfolio_methodology) as any} /></section>
      <section><h3 className="mb-2 text-sm font-semibold">Datasets & provenance</h3>
        <ul className="space-y-1 text-xs">{s.datasets.map((d: any) => <li key={d.id}>{d.name} · {d.kind} · {d.rows} rows · sha {d.sha256} {d.synthetic && <Badge tone="demo">synthetic</Badge>}</li>)}</ul>
        <p className="mt-2 text-xs text-muted-foreground">{s.provenance.point_in_time}</p></section>
      <section><h3 className="mb-2 text-sm font-semibold">Limitations</h3><ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">{s.limitations.map((l: string) => <li key={l}>{l}</li>)}</ul></section>
    </div>
  );
}

export default function ReportsPage() {
  const [sp, setSp] = useSearchParams();
  const list = useQuery({ queryKey: ["reports"], queryFn: () => api("/reports", { query: { page_size: 50 } }) });
  const bts = useQuery({ queryKey: ["backtests", "succeeded"], queryFn: () => api("/backtests", { query: { page_size: 100 } }) });
  const cjs = useQuery({ queryKey: ["cleaning", "list"], queryFn: () => api("/cleaning/jobs", { query: { page_size: 50 } }) });
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState("FinSight research report");
  const [bt, setBt] = useState("");
  const [cj, setCj] = useState("");
  const [del, setDel] = useState<number | null>(null);
  const id = Number(sp.get("id")) || list.data?.items?.[0]?.id;
  const create = useAction(() => api("/reports", { method: "POST", body: { title, backtest_id: bt ? Number(bt) : null, cleaning_job_id: cj ? Number(cj) : null } }), {
    success: "Report generated", invalidate: [["reports"]], onSuccess: (r: any) => { setCreating(false); setSp({ id: String(r.id) }); },
  });
  const remove = useAction((rid: number) => api(`/reports/${rid}`, { method: "DELETE" }), { success: "Report deleted", invalidate: [["reports"]], onSuccess: () => { setDel(null); setSp({}); } });
  if (list.isLoading) return <LoadingBlock rows={8} />;
  if (list.error) return <ErrorState error={list.error} />;
  return (
    <div className="space-y-4">
      <PageHeader title="Research & Reports" description="Generate reproducible reports (PDF, JSON, CSV) that separate actual results, synthetic demonstrations and unverified targets."
        actions={<Button onClick={() => setCreating(true)}><Plus /> New report</Button>} />
      <div className="grid gap-4 xl:grid-cols-[300px_1fr]">
        <Card>
          <CardHeader title="Reports" icon={<FileText />} />
          {list.data.items.length === 0 ? <EmptyState title="No reports yet" action={<Button size="sm" onClick={() => setCreating(true)}>Generate a report</Button>} /> : (
            <ul className="divide-y">{list.data.items.map((r: any) => (
              <li key={r.id} className={cn("flex items-center gap-2 px-4 py-2.5 hover:bg-muted/40", id === r.id && "bg-primary/5")}>
                <button type="button" className="min-w-0 flex-1 text-left" onClick={() => setSp({ id: String(r.id) })}>
                  <p className="truncate text-sm">{r.title}</p>
                  <p className="text-[11px] text-muted-foreground">{date(r.created_at, true)} · <Badge tone={CLASS_TONE[r.data_classification]}>{r.data_classification}</Badge></p>
                </button>
                <Button size="icon-sm" variant="ghost" aria-label="Delete report" onClick={() => setDel(r.id)}><Trash2 /></Button>
              </li>))}</ul>
          )}
        </Card>
        <Card><CardBody>{id ? <ReportView id={id} /> : <EmptyState title="Select a report" />}</CardBody></Card>
      </div>
      <PaperSection4 />
      <Dialog open={creating} onOpenChange={setCreating} title="Generate report" description="Choose the results to include. Reports always contain provenance, methodology, cost assumptions, targets and limitations."
        footer={<Button onClick={() => create.mutate()} loading={create.isPending} disabled={!title}>Generate</Button>}>
        <div className="space-y-3">
          <Field label="Title" htmlFor="rt"><Input id="rt" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
          <Field label="Backtest (optional)" htmlFor="rb"><Select id="rb" value={bt} onChange={(e) => setBt(e.target.value)}><option value="">None</option>
            {bts.data?.items?.filter((b: any) => b.status === "succeeded").map((b: any) => <option key={b.id} value={b.id}>#{b.id} {b.name} ({b.data_mode})</option>)}</Select></Field>
          <Field label="Cleaning job (optional)" htmlFor="rc"><Select id="rc" value={cj} onChange={(e) => setCj(e.target.value)}><option value="">None</option>
            {cjs.data?.items?.filter((c: any) => c.status === "succeeded").map((c: any) => <option key={c.id} value={c.id}>#{c.id} {c.dataset_name}</option>)}</Select></Field>
        </div>
      </Dialog>
      <ConfirmDialog open={del !== null} onOpenChange={(o) => !o && setDel(null)} title="Delete report?" description="The generated PDF is removed too." destructive confirmLabel="Delete" onConfirm={() => del && remove.mutate(del)} loading={remove.isPending} />
    </div>
  );
}
