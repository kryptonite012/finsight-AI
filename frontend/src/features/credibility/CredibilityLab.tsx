import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, Download, FlaskConical, Scale, ShieldCheck, Target, X } from "lucide-react";
import { api, download } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { date, fixed, pct, titleCase } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox, Field, Input, Textarea } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock, Notice, StatusBadge } from "@/components/ui/feedback";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { KV, PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { LineSeriesChart } from "@/components/charts";
import { ArticleDetail } from "@/features/news/ArticleDetail";
import { ClustersCard, SourcesCard, StackerCard } from "./PaperCredibility";

const EXAMPLES = [
  { title: "BREAKING!!! Jalvayu Renewables to win MASSIVE Rs 9,000 crore order — sure shot multibagger", body: "Sources say the deal is guaranteed. Act now before it's too late!!", publisher: "Unknown Telegram channel" },
  { title: "Bharat Gridworks bags Rs 480 crore order from State Power Board (Demo)", body: "Bharat Gridworks said in an exchange filing that it has received a Rs 480 crore order for a transmission line project.", publisher: "Demo Market Wire" },
];

function TargetsTable({ rows }: { rows: any[] }) {
  return (
    <DataTable rows={rows} rowKey={(r: any) => r.target} columns={[
      { key: "t", header: "Research target", cell: (r: any) => <div><p className="text-sm">{r.target}</p><p className="text-[11px] text-muted-foreground">{r.scope_note}</p></div> },
      { key: "s", header: "Status", cell: (r: any) => <Badge tone={r.status === "Met" ? "positive" : r.status === "Not met" ? "negative" : "neutral"}>{r.status}</Badge> },
      { key: "a", header: "Actual", align: "right", cell: (r: any) => <span className="num">{r.actual === null ? "—" : typeof r.actual === "number" && r.actual <= 1 ? fixed(r.actual, 3) : r.actual}</span> },
      { key: "m", header: "Missing dependency / evidence", cell: (r: any) => <span className="text-xs text-muted-foreground">{r.missing_dependency ?? r.evidence}</span> },
    ]} />
  );
}

function ModelEval({ m }: { m: any }) {
  const t = m.metrics?.test;
  if (!t) return null;
  const cm = t.confusion_matrix?.matrix ?? [[0, 0], [0, 0]];
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <div>
        <KV cols={1} items={[
          ["Accuracy", fixed(t.accuracy, 3)], ["Macro-F1", fixed(t.macro_f1, 3)], ["F1 credible / not", `${fixed(t.f1_credible, 3)} / ${fixed(t.f1_not_credible, 3)}`],
          ["Precision · recall (credible)", `${fixed(t.precision_credible, 3)} · ${fixed(t.recall_credible, 3)}`],
          ["False-positive rate", pct(t.false_positive_rate, 1)], ["False-negative rate", pct(t.false_negative_rate, 1)],
          ["Brier · ECE", `${fixed(t.brier, 3)} · ${fixed(t.ece, 3)}`], ["Test n", t.n],
        ]} />
        <p className="mt-2 text-[11px] text-muted-foreground">FPR = credible items flagged as not credible; FNR = misinformation passed as credible.</p>
      </div>
      <div>
        <p className="mb-2 text-xs font-medium text-muted-foreground">Confusion matrix (rows = truth)</p>
        <table className="num w-full text-center text-sm">
          <thead><tr><th /><th className="text-xs font-normal text-muted-foreground">pred: not cred.</th><th className="text-xs font-normal text-muted-foreground">pred: credible</th></tr></thead>
          <tbody>
            {["not credible", "credible"].map((lab, i) => (
              <tr key={lab}><td className="pr-2 text-left text-xs text-muted-foreground">{lab}</td>
                {cm[i].map((v: number, j: number) => <td key={j} className={`rounded p-3 ${i === j ? "bg-info/15" : "bg-warning/10"}`}>{v}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
      <div>
        <p className="mb-2 text-xs font-medium text-muted-foreground">Reliability diagram (test split)</p>
        <LineSeriesChart height={180} data={(t.reliability ?? []).map((r: any) => ({ date: r.mean_predicted.toFixed(2), observed: r.observed_rate, ideal: r.mean_predicted }))}
          format={(v) => v.toFixed(2)} yDomain={[0, 1]} series={[{ key: "observed", label: "Observed rate", color: "#3987e5" }, { key: "ideal", label: "Perfect calibration", color: "#8b93a7", dashed: true }]} />
      </div>
    </div>
  );
}

export default function CredibilityLab() {
  const { user } = useAuth();
  const [form, setForm] = useState({ title: "", body: "", publisher: "", url: "", demo: true });
  const [resultId, setResultId] = useState<number | null>(null);
  const status = useQuery({ queryKey: ["credibility", "status"], queryFn: () => api("/credibility/models/status") });
  const evals = useQuery({ queryKey: ["credibility", "evaluations"], queryFn: () => api("/credibility/evaluations") });
  const isReviewer = user?.role === "admin" || user?.role === "analyst";
  const queue = useQuery({ queryKey: ["credibility", "feedback"], queryFn: () => api("/credibility/feedback", { query: { status: "pending", page_size: 50 } }), enabled: isReviewer });
  const analyze = useAction(() => api("/credibility/analyze", { method: "POST", body: { title: form.title, body: form.body, publisher: form.publisher || "User submitted", url: form.url || null, demo_universe: form.demo } }), {
    success: (r: any) => (r.duplicate ? "Identical article already analysed" : "Analysis complete"), onSuccess: (r: any) => setResultId(r.article_id), invalidate: [["news"]],
  });
  const review = useAction(({ id, s }: { id: number; s: string }) => api(`/credibility/feedback/${id}/review`, { method: "POST", body: { review_status: s } }), {
    success: "Review saved", invalidate: [["credibility", "feedback"]],
  });

  return (
    <div className="space-y-4">
      <PageHeader title="Credibility Lab" description="Analyse claims against primary-source evidence, inspect model calibration, and track research targets honestly." />
      <Tabs defaultValue="analyze">
        <TabsList>
          <TabsTrigger value="analyze">Analyse an article</TabsTrigger>
          <TabsTrigger value="models">Models & evaluation</TabsTrigger>
          <TabsTrigger value="paper">Combined model & sources</TabsTrigger>
          <TabsTrigger value="method">Method</TabsTrigger>
          <TabsTrigger value="targets">Research targets</TabsTrigger>
          {isReviewer && <TabsTrigger value="review">Review queue</TabsTrigger>}
        </TabsList>

        <TabsContent value="analyze">
          <div className="grid gap-4 xl:grid-cols-[420px_1fr]">
            <Card>
              <CardHeader title="Submit text" icon={<ShieldCheck />} description="Stored privately with provenance; linked against the selected symbol universe." />
              <CardBody className="space-y-3">
                <Field label="Headline" htmlFor="ct"><Input id="ct" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
                <Field label="Body" htmlFor="cb"><Textarea id="cb" rows={6} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} /></Field>
                <div className="grid grid-cols-2 gap-3">
                  <Field label="Publisher" htmlFor="cp"><Input id="cp" value={form.publisher} onChange={(e) => setForm({ ...form, publisher: e.target.value })} /></Field>
                  <Field label="URL" htmlFor="cu"><Input id="cu" type="url" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} /></Field>
                </div>
                <Checkbox id="cdemo" label="Link against the DEMO universe (fictional companies)" checked={form.demo} onChange={(v) => setForm({ ...form, demo: v })} />
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => analyze.mutate()} loading={analyze.isPending} disabled={form.title.trim().length < 5}>Analyse</Button>
                  {EXAMPLES.map((e, i) => <Button key={i} size="sm" variant="ghost" onClick={() => setForm({ ...form, ...e, demo: true })}><FlaskConical /> Example {i + 1}</Button>)}
                </div>
                <Notice tone="info">The output is a model assessment with stated uncertainty — not a factual determination about any company, person or publisher.</Notice>
              </CardBody>
            </Card>
            <Card>
              <CardBody>{resultId ? <ArticleDetail id={resultId} /> : <EmptyState icon={<Scale />} title="No analysis yet" description="Submit a headline (or try an example) to see claims, evidence matching, credibility and sentiment side by side." />}</CardBody>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="models">
          <div className="space-y-4">
            <Card>
              <CardHeader title="Active components" />
              <CardBody>
                {status.isLoading ? <LoadingBlock /> : status.error ? <ErrorState error={status.error} compact /> : (
                  <KV items={[
                    ["Sentiment model", `${status.data.sentiment.name}${status.data.sentiment.is_fallback ? " (fallback)" : ""}`],
                    ["Credibility model", status.data.credibility.active ? `${status.data.credibility.active.name} ${status.data.credibility.active.version}` : status.data.credibility.fallback],
                    ["Credibility provenance", status.data.credibility.active?.provenance ?? "heuristic"],
                    ["Synthetic training data", status.data.credibility.active ? (status.data.credibility.active.synthetic_training_data ? "yes" : "no") : "n/a"],
                    ["NLI stance model", status.data.nli.note],
                    ["Signal half-life", `${status.data.aggregation_defaults.half_life_days} days`],
                  ]} />
                )}
                {status.data?.sentiment.load_error && <p className="mt-3 text-[11px] text-muted-foreground">FinBERT load status: {status.data.sentiment.load_error.slice(0, 220)}</p>}
              </CardBody>
            </Card>
            {evals.data?.overview?.synthetic_sanity_check && (
              <Notice tone="demo" title={evals.data.overview.synthetic_sanity_check.label}>
                Misinformation flagged (suspect/contradicted): {pct(evals.data.overview.synthetic_sanity_check.not_credible_flagged_rate, 1)} · genuine items falsely flagged: {pct(evals.data.overview.synthetic_sanity_check.credible_false_flag_rate, 1)} · genuine items verified: {pct(evals.data.overview.synthetic_sanity_check.credible_verified_rate, 1)} (n = {evals.data.overview.synthetic_sanity_check.n}).
              </Notice>
            )}
            {evals.isLoading ? <LoadingBlock /> : (evals.data?.models ?? []).length === 0 ? (
              <Card><EmptyState title="No trained credibility models" description="Train one in Model Training using a labelled dataset." /></Card>
            ) : evals.data.models.map((m: any) => (
              <Card key={m.id}>
                <CardHeader title={`${m.name} · ${m.version}`} description={m.training_data}
                  actions={<>{m.synthetic && <Badge tone="demo">synthetic training data</Badge>}<Badge tone="info">{m.provenance}</Badge><StatusBadge status={m.is_active ? "approved" : m.lifecycle} />{m.is_active && <Badge tone="positive">active</Badge>}</>} />
                <CardBody><ModelEval m={m} /><p className="mt-3 text-xs text-muted-foreground">{m.notes}</p></CardBody>
              </Card>
            ))}
          </div>
        </TabsContent>

        <TabsContent value="paper">
          <div className="grid gap-4">
            <StackerCard canTrain={isReviewer} />
            <div className="grid gap-4 xl:grid-cols-2"><SourcesCard /><ClustersCard /></div>
          </div>
        </TabsContent>

        <TabsContent value="method">
          <Card>
            <CardBody className="space-y-4 text-sm leading-relaxed">
              <div><p className="font-medium">Pipeline</p><p className="text-muted-foreground">Claim extraction → company linking → retrieval of primary-source documents first seen before the as-of time → stance (denials, numeric agreement ±10%, polarity, 7-day proximity) → separate classifier probability → documented status rules.</p></div>
              <div><p className="font-medium">Credibility-weighted sentiment</p>
                <pre className="num mt-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">{`w_k    = c_k · r_k · exp(−λ·age_k) · 1/cluster_size_k
S(i,t) = Σ w_k·σ_k / Σ w_k        σ_k = p_pos − p_neg
c̄(i,t) = Σ r_k e^(−λ·age) d_k c_k / Σ r_k e^(−λ·age) d_k   (None if no news)
eligible: first_seen ≤ 15:30 IST cutoff, age ≤ window, assessment as_of ≤ cutoff, status ≠ contradicted`}</pre></div>
              <div><p className="font-medium">Exposure gate</p>
                <pre className="num mt-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">{`g_t = clip((c̄_t − c_low) / (c_high − c_low), g_min, 1)
w_exec = g_t · w_policy + (1 − g_t) · w_cash       (no news ⇒ c̄ = c_no_news, no shrinkage)`}</pre></div>
              <div><p className="font-medium">Status rules</p><p className="text-muted-foreground">Contradicted evidence → contradicted. Supported evidence → verified. Conflicting → unverified (low confidence). No evidence → likely credible only for a calibrated P ≥ 0.7; suspect for P ≤ 0.3; otherwise unverified. A missing filing is never proof of falsity.</p></div>
            </CardBody>
          </Card>
        </TabsContent>

        <TabsContent value="targets">
          <Card>
            <CardHeader title="Research targets" icon={<Target />} description="Marked Met only when a real (non-synthetic) evaluation supports it." />
            {evals.isLoading ? <LoadingBlock /> : <TargetsTable rows={evals.data?.research_targets ?? []} />}
          </Card>
        </TabsContent>

        {isReviewer && (
          <TabsContent value="review">
            <Card>
              <CardHeader title="Pending analyst feedback" description="Accepted feedback forms a separate retraining set — never mixed into evaluation labels."
                actions={<Button size="sm" variant="secondary" onClick={() => download("/credibility/feedback/export", undefined, "reviewed_feedback.csv")}><Download /> Export accepted</Button>} />
              <DataTable rows={queue.data?.items} loading={queue.isLoading} rowKey={(r: any) => r.id} empty={<EmptyState title="Queue is empty" />}
                columns={[
                  { key: "t", header: "Article", cell: (r: any) => <p className="max-w-md text-sm">{r.title}</p> },
                  { key: "o", header: "Model said", cell: (r: any) => <Badge>{titleCase(r.original_status)}</Badge> },
                  { key: "l", header: "Analyst label", cell: (r: any) => <Badge tone="info">{r.analyst_label}</Badge> },
                  { key: "c", header: "Comment", cell: (r: any) => <span className="text-xs">{r.comment}</span> },
                  { key: "d", header: "Submitted", cell: (r: any) => <span className="text-xs">{date(r.created_at)}</span> },
                  { key: "a", header: "", align: "right", cell: (r: any) => (
                    <div className="flex justify-end gap-1">
                      <Button size="sm" variant="secondary" onClick={() => review.mutate({ id: r.id, s: "accepted" })}><Check /> Accept</Button>
                      <Button size="sm" variant="ghost" onClick={() => review.mutate({ id: r.id, s: "rejected" })}><X /> Reject</Button>
                    </div>) },
                ]} />
            </Card>
          </TabsContent>
        )}
      </Tabs>
    </div>
  );
}
