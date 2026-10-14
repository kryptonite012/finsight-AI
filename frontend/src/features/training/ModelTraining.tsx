import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Ban, BrainCircuit, CheckCircle2, Cpu, Play, Power, PowerOff, Undo2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { useEventStream } from "@/lib/events";
import { date, fixed } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock, Notice, Progress, StatusBadge } from "@/components/ui/feedback";
import { Dialog, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { KV, PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { LineSeriesChart } from "@/components/charts";

const LIFECYCLE_STEPS = ["registered", "trained", "evaluated", "approved"];

function RunDetail({ id }: { id: number }) {
  const { jobs } = useEventStream();
  const q = useQuery({ queryKey: ["training", id], queryFn: () => api(`/rl/training-jobs/${id}`),
    refetchInterval: (s) => (s.state.data && ["queued", "running"].includes(s.state.data.status) ? 2500 : false) });
  const cancel = useAction(() => api(`/jobs/${q.data.job_id}/cancel`, { method: "POST" }), { success: "Cancellation requested", invalidate: [["training"]] });
  if (q.isLoading) return <LoadingBlock rows={8} />;
  if (q.error) return <ErrorState error={q.error} />;
  const r = q.data;
  const live = r.job_id ? jobs[r.job_id] : undefined;
  const status = live?.status ?? r.status;
  const rewards = (r.curves?.episode_reward ?? []).map((v: number, i: number) => ({ date: String(r.curves.episode_timestep?.[i] ?? i), reward: v }));
  const losses = (r.curves?.loss ?? []).map((l: any) => ({ date: String(l.t), loss: l.loss }));
  const t = r.metrics?.test;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2"><StatusBadge status={status} /><Badge>{r.family}</Badge><Badge tone="info">{r.algorithm}</Badge><span className="text-xs text-muted-foreground">seed {r.seed}</span></div>
      {(status === "running" || status === "queued") && (
        <div className="space-y-2">
          <Progress value={live?.progress ?? r.progress ?? 0} />
          <div className="flex items-center justify-between text-xs text-muted-foreground"><span>{live?.stage ?? r.stage ?? "queued"}</span>
            <Button size="sm" variant="destructive" onClick={() => cancel.mutate()} loading={cancel.isPending}><Ban /> Cancel</Button></div>
        </div>
      )}
      {r.error && <Notice tone="negative" title="Training failed (diagnostics)"><pre className="whitespace-pre-wrap text-[11px]">{r.error}</pre></Notice>}
      <KV items={[["Started", date(r.started_at, true)], ["Finished", date(r.finished_at, true)], ["Device", r.hardware?.device ?? "—"], ["Torch", r.hardware?.torch ?? "—"],
        ["CUDA", r.hardware?.cuda_available ? "yes" : "no"], ["Registered model", r.model_version_id ? `#${r.model_version_id}` : "—"]]} />
      {rewards.length > 0 && <div><p className="mb-1 text-xs font-medium text-muted-foreground">Episode reward (cost-aware, drawdown-penalised)</p><LineSeriesChart data={rewards} height={200} format={(v) => v.toFixed(3)} series={[{ key: "reward", label: "Episode reward", color: "#3987e5" }]} /></div>}
      {losses.length > 0 && <div><p className="mb-1 text-xs font-medium text-muted-foreground">Training loss</p><LineSeriesChart data={losses} height={180} format={(v) => v.toFixed(3)} series={[{ key: "loss", label: "Loss", color: "#d95926" }]} /></div>}
      {r.metrics && Object.keys(r.metrics).length > 0 && (
        <div className="rounded-lg border p-3">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Evaluation</p>
          {t ? <KV items={[["Test accuracy", fixed(t.accuracy, 3)], ["Macro-F1", fixed(t.macro_f1, 3)], ["ECE", fixed(t.ece, 3)], ["Brier", fixed(t.brier, 3)], ["Split", JSON.stringify(r.metrics.split)]]} />
            : <KV items={Object.entries(r.metrics).filter(([, v]) => typeof v !== "object").map(([k, v]) => [k.replace(/_/g, " "), typeof v === "number" ? fixed(v, 3) : String(v)]) as any} />}
          {r.metrics.scope_note && <p className="mt-2 text-xs text-muted-foreground">{r.metrics.scope_note}</p>}
          {r.metrics.validation_window && <p className="mt-2 text-xs text-muted-foreground">Validation is in-sample to model selection. Use a walk-forward backtest for out-of-sample evaluation.</p>}
        </div>
      )}
      <div><p className="mb-1 text-xs font-medium text-muted-foreground">Logs</p><pre className="num max-h-40 overflow-auto rounded-md bg-muted p-2 text-[11px]">{(r.logs ?? []).join("\n")}</pre></div>
    </div>
  );
}

export default function ModelTraining() {
  const { user } = useAuth();
  const { jobs } = useEventStream();
  const algos = useQuery({ queryKey: ["rl", "algorithms"], queryFn: () => api("/rl/algorithms") });
  const runs = useQuery({ queryKey: ["training", "list"], queryFn: () => api("/rl/training-jobs", { query: { page_size: 50 } }), refetchInterval: 10000 });
  const models = useQuery({ queryKey: ["models"], queryFn: () => api("/rl/models") });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api("/datasets", { query: { page_size: 100 } }) });
  const [family, setFamily] = useState<"rl" | "credibility">("rl");
  const [algo, setAlgo] = useState("ppo");
  const [steps, setSteps] = useState(8000);
  const [seed, setSeed] = useState(42);
  const [mode, setMode] = useState("weighted");
  const [trainEnd, setTrainEnd] = useState("2023-06-30");
  const [dsId, setDsId] = useState<number | "">("");
  const [C, setC] = useState(1);
  const [registryKey, setRegistryKey] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const start = useAction(() => api("/rl/training-jobs", { method: "POST", body: family === "rl"
    ? { family, algorithm: algo, seed, config: { timesteps: steps, sentiment_mode: mode, train_end: trainEnd || null } }
    : { family, algorithm: "logreg", seed, config: { dataset_id: dsId, C, registry_key: registryKey || null } } }), {
    success: "Training job queued", invalidate: [["training", "list"]], onSuccess: (r: any) => setOpen(r.resource_id),
  });
  const lifecycle = useAction(({ id, action }: { id: number; action: string }) => api(`/rl/models/${id}/lifecycle`, { method: "POST", body: { action } }), {
    success: (r: any) => `${r.name} → ${r.lifecycle}${r.is_active ? " (active)" : ""}`, invalidate: [["models"], ["credibility"]],
  });
  const labelled = (datasets.data?.items ?? []).filter((d: any) => d.kind === "labeled_news");

  return (
    <div className="space-y-4">
      <PageHeader title="Model Training" description="Train PPO/DQN portfolio policies and credibility classifiers in background workers; register, evaluate, approve and roll back versions." />
      {algos.data && (
        <Notice tone={algos.data.rl_available ? "info" : "warning"} icon={<Cpu />} title={`Compute: ${algos.data.hardware.device?.toUpperCase() ?? "CPU"}${algos.data.hardware.gpu ? ` (${algos.data.hardware.gpu})` : ""}`}>
          {algos.data.rl_status}. {algos.data.hardware.cuda_available ? "GPU acceleration available." : "No GPU detected — CPU training works for reduced budgets (a few thousand to tens of thousands of steps)."}
        </Notice>
      )}
      <Tabs defaultValue="train">
        <TabsList><TabsTrigger value="train">Train</TabsTrigger><TabsTrigger value="registry">Model registry</TabsTrigger><TabsTrigger value="spec">Environment spec</TabsTrigger></TabsList>
        <TabsContent value="train">
          <div className="grid gap-4 xl:grid-cols-[380px_1fr]">
            <Card>
              <CardHeader title="New training run" icon={<BrainCircuit />} />
              <CardBody className="space-y-3">
                <Field label="Model family" htmlFor="tf"><Select id="tf" value={family} onChange={(e) => { setFamily(e.target.value as any); setAlgo(e.target.value === "rl" ? "ppo" : "logreg"); }}>
                  <option value="rl">Portfolio policy (RL)</option><option value="credibility">Credibility classifier</option></Select></Field>
                {family === "rl" ? (
                  <>
                    <Field label="Algorithm" htmlFor="ta"><Select id="ta" value={algo} onChange={(e) => setAlgo(e.target.value)}>
                      <option value="ppo">PPO — continuous weights via softmax</option><option value="dqn">DQN — discrete portfolio templates</option></Select></Field>
                    <Field label="Sentiment features" htmlFor="tm"><Select id="tm" value={mode} onChange={(e) => setMode(e.target.value)}>
                      <option value="weighted">Credibility-weighted</option><option value="unfiltered">Unfiltered</option><option value="none">None (price only)</option></Select></Field>
                    <div className="grid grid-cols-2 gap-2">
                      <Field label="Timesteps" htmlFor="tt"><Input id="tt" type="number" min={500} value={steps} onChange={(e) => setSteps(Number(e.target.value))} /></Field>
                      <Field label="Seed" htmlFor="tsd"><Input id="tsd" type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></Field>
                    </div>
                    <Field label="Training ends (validation follows)" htmlFor="te" hint="Demo universe; scaler fitted on training rows only"><Input id="te" type="date" value={trainEnd} onChange={(e) => setTrainEnd(e.target.value)} /></Field>
                  </>
                ) : (
                  <>
                    <Field label="Labelled dataset" htmlFor="td" hint={labelled.length ? "Columns: title, body, label (+ optional publisher, url)" : "Upload a labelled CSV in the Data Quality Center"}>
                      <Select id="td" value={dsId} onChange={(e) => setDsId(e.target.value ? Number(e.target.value) : "")}>
                        <option value="">Select…</option>{labelled.map((d: any) => <option key={d.id} value={d.id}>{d.name}{d.is_demo ? " [synthetic]" : ""}</option>)}</Select></Field>
                    <div className="grid grid-cols-2 gap-2">
                      <Field label="Regularisation C" htmlFor="tc"><Input id="tc" type="number" step="0.1" value={C} onChange={(e) => setC(Number(e.target.value))} /></Field>
                      <Field label="Seed" htmlFor="tsd2"><Input id="tsd2" type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></Field>
                    </div>
                    <Field label="Research registry key (optional)" htmlFor="trk" hint="e.g. fakenewsnet — only real datasets count toward targets">
                      <Select id="trk" value={registryKey} onChange={(e) => setRegistryKey(e.target.value)}>
                        <option value="">None</option><option value="fakenewsnet">fakenewsnet</option><option value="liar">liar</option><option value="indian_fin_misinfo">indian_fin_misinfo</option>
                      </Select></Field>
                  </>
                )}
                <Button className="w-full" onClick={() => start.mutate()} loading={start.isPending} disabled={family === "credibility" && !dsId}><Play /> Start training</Button>
                <p className="text-[11px] text-muted-foreground">Training never runs in the API process. Status persists — refresh freely.</p>
              </CardBody>
            </Card>
            <Card>
              <CardHeader title="Training runs" />
              {runs.error ? <ErrorState error={runs.error} /> : (
                <DataTable loading={runs.isLoading} rows={runs.data?.items} rowKey={(r: any) => r.id} onRowClick={(r: any) => setOpen(r.id)}
                  empty={<EmptyState icon={<BrainCircuit />} title="No training runs yet" />}
                  columns={[
                    { key: "i", header: "Run", cell: (r: any) => <span className="num">#{r.id}</span> },
                    { key: "a", header: "Model", cell: (r: any) => <span className="text-sm">{r.algorithm.toUpperCase()} <span className="text-xs text-muted-foreground">{r.family}</span></span> },
                    { key: "s", header: "Status", cell: (r: any) => { const lj = r.job_id ? jobs[r.job_id] : undefined; const st = lj?.status ?? r.status;
                      return <div className="w-36 space-y-1"><StatusBadge status={st} />{(st === "running" || st === "queued") && <Progress value={lj?.progress ?? r.progress ?? 0} />}</div>; } },
                    { key: "m", header: "Key metric", align: "right", cell: (r: any) => <span className="num text-xs">{r.metrics?.test ? `F1 ${fixed(r.metrics.test.macro_f1, 3)}` : r.metrics?.validation_sharpe_with_gate !== undefined ? `val SR ${fixed(r.metrics.validation_sharpe_with_gate)}` : "—"}</span> },
                    { key: "c", header: "Created", hideOnMobile: true, cell: (r: any) => <span className="text-xs">{date(r.created_at, true)}</span> },
                  ]} />
              )}
            </Card>
          </div>
        </TabsContent>
        <TabsContent value="registry">
          <Card>
            <CardHeader title="Model registry" description="Provenance: pretrained_downloaded · trained_by_project · heuristic. Lifecycle: registered → trained → evaluated → approved (→ retired)." />
            <DataTable loading={models.isLoading} rows={models.data} rowKey={(r: any) => r.id} empty={<EmptyState title="No models registered" />}
              columns={[
                { key: "n", header: "Model", cell: (r: any) => <div><p className="text-sm font-medium">{r.name}</p><p className="num text-[10px] text-muted-foreground">{r.version}</p></div> },
                { key: "f", header: "Family", cell: (r: any) => <Badge>{r.family}</Badge> },
                { key: "p", header: "Provenance", cell: (r: any) => <div className="space-y-1"><Badge tone="info">{r.provenance}</Badge>{r.synthetic_training_data && <Badge tone="demo">synthetic data</Badge>}</div> },
                { key: "l", header: "Lifecycle", cell: (r: any) => (
                  <div className="flex items-center gap-1">{LIFECYCLE_STEPS.map((s) => <span key={s} title={s} className={`h-1.5 w-5 rounded-full ${LIFECYCLE_STEPS.indexOf(s) <= LIFECYCLE_STEPS.indexOf(r.lifecycle) ? "bg-primary" : "bg-muted"}`} />)}
                    <span className="ml-1 text-xs">{r.lifecycle}{r.is_active ? " · active" : ""}</span></div>) },
                { key: "m", header: "Metrics", cell: (r: any) => <span className="num text-xs">{r.metrics?.test ? `acc ${fixed(r.metrics.test.accuracy, 3)} · F1 ${fixed(r.metrics.test.macro_f1, 3)} · ECE ${fixed(r.metrics.test.ece, 3)}` : r.metrics?.validation_sharpe_with_gate !== undefined ? `val Sharpe ${fixed(r.metrics.validation_sharpe_with_gate)}` : "—"}</span> },
                { key: "a", header: "Actions", align: "right", cell: (r: any) => (
                  <div className="flex flex-wrap justify-end gap-1">
                    {r.lifecycle === "evaluated" && (r.owned || user?.role === "admin") && <Button size="sm" variant="secondary" onClick={() => lifecycle.mutate({ id: r.id, action: "approve" })}><CheckCircle2 /> Approve</Button>}
                    {r.family === "credibility" && !r.is_active && ["evaluated", "approved"].includes(r.lifecycle) && (user?.role === "admin" || user?.role === "analyst") &&
                      <Button size="sm" onClick={() => lifecycle.mutate({ id: r.id, action: "activate" })}><Power /> Activate</Button>}
                    {r.is_active && <Button size="sm" variant="secondary" onClick={() => lifecycle.mutate({ id: r.id, action: "deactivate" })}><Undo2 /> Roll back</Button>}
                    {r.lifecycle !== "retired" && (r.owned || user?.role === "admin") && <Button size="sm" variant="ghost" onClick={() => lifecycle.mutate({ id: r.id, action: "retire" })}><PowerOff /> Retire</Button>}
                  </div>) },
              ]} />
            <p className="px-4 pb-4 text-[11px] text-muted-foreground">Activating a credibility model re-assesses all news in a background job. Rolling back returns to the uncalibrated heuristic baseline. Models trained on synthetic data are labelled as such everywhere.</p>
          </Card>
        </TabsContent>
        <TabsContent value="spec">
          <Card><CardBody className="space-y-3 text-sm">
            {algos.data ? <>
              <KV cols={1} items={[["State", algos.data.state], ["PPO action space", algos.data.action_spaces.ppo], ["DQN action space", algos.data.action_spaces.dqn], ["Reward", algos.data.reward], ["Gate", algos.data.gate]]} />
              <DataTable dense rows={algos.data.dqn_actions} rowKey={(r: any) => r.index} columns={[
                { key: "i", header: "#", cell: (r: any) => r.index }, { key: "n", header: "DQN template", cell: (r: any) => <span className="num">{r.name}</span> }, { key: "d", header: "Description", cell: (r: any) => r.description }]} />
            </> : <LoadingBlock />}
          </CardBody></Card>
        </TabsContent>
      </Tabs>
      <Dialog side open={open !== null} onOpenChange={(o) => !o && setOpen(null)} title={`Training run #${open}`}>{open && <RunDetail id={open} />}</Dialog>
    </div>
  );
}
