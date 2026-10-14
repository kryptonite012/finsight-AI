import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BookOpenCheck, FlaskConical, Plus, Save, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { date, fixed, pct } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock, Notice, StatusBadge } from "@/components/ui/feedback";
import { ConfirmDialog, Dialog } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { cn } from "@/lib/utils";

const empty = { name: "", description: "", hypothesis: "", tags: [] as string[], notes: "", status: "active" };

export default function ExperimentTracker() {
  const nav = useNavigate();
  const list = useQuery({ queryKey: ["experiments"], queryFn: () => api("/experiments") });
  const [sel, setSel] = useState<number | null>(null);
  const [form, setForm] = useState<any>(empty);
  const [creating, setCreating] = useState(false);
  const [del, setDel] = useState(false);
  const exp = list.data?.find((e: any) => e.id === (sel ?? list.data?.[0]?.id));
  const create = useAction(() => api("/experiments", { method: "POST", body: form }), { success: "Experiment created", invalidate: [["experiments"]], onSuccess: (r: any) => { setSel(r.id); setCreating(false); } });
  const save = useAction((e: any) => api(`/experiments/${e.id}`, { method: "PUT", body: { name: e.name, description: e.description, hypothesis: e.hypothesis, tags: e.tags, notes: e.notes, status: e.status } }), { success: "Saved", invalidate: [["experiments"]] });
  const remove = useAction(() => api(`/experiments/${exp.id}`, { method: "DELETE" }), { success: "Deleted", invalidate: [["experiments"]], onSuccess: () => { setSel(null); setDel(false); } });
  const [draft, setDraft] = useState<any>(null);
  const cur = draft?.id === exp?.id ? draft : exp;

  if (list.isLoading) return <LoadingBlock rows={8} />;
  if (list.error) return <ErrorState error={list.error} onRetry={() => list.refetch()} />;
  const strategies = Array.from(new Set((exp?.backtests ?? []).flatMap((b: any) => Object.keys(b.headline ?? {})))) as string[];
  return (
    <div className="space-y-4">
      <PageHeader title="Experiment Tracker" description="Group backtests under a hypothesis, record notes, and keep an honest count of trials for multiple-testing adjustment."
        actions={<Button onClick={() => { setForm(empty); setCreating(true); }}><Plus /> New experiment</Button>} />
      <div className="grid gap-4 xl:grid-cols-[300px_1fr]">
        <Card>
          <CardHeader title="Experiments" icon={<BookOpenCheck />} />
          {list.data.length === 0 ? <EmptyState title="No experiments" action={<Button size="sm" onClick={() => setCreating(true)}>Create one</Button>} /> : (
            <ul className="divide-y">{list.data.map((e: any) => (
              <li key={e.id}><button type="button" onClick={() => { setSel(e.id); setDraft(null); }} className={cn("w-full px-4 py-3 text-left hover:bg-muted/40", exp?.id === e.id && "bg-primary/5")}>
                <p className="text-sm font-medium">{e.name}</p>
                <p className="text-[11px] text-muted-foreground">{e.backtests.length} backtests · {e.trial_count} trials · {e.status}</p>
              </button></li>))}</ul>
          )}
        </Card>
        {cur ? (
          <div className="space-y-4">
            <Card>
              <CardHeader title={cur.name} description={`Created ${date(cur.created_at)} · updated ${date(cur.updated_at, true)}`}
                actions={<>
                  <Button size="sm" variant="secondary" onClick={() => nav(`/app/backtests?experiment=${cur.id}`)}><FlaskConical /> Add backtest</Button>
                  <Button size="sm" onClick={() => save.mutate(cur)} loading={save.isPending}><Save /> Save</Button>
                  <Button size="sm" variant="ghost" className="text-negative" aria-label="Delete experiment" onClick={() => setDel(true)}><Trash2 /></Button>
                </>} />
              <CardBody className="grid gap-3 md:grid-cols-2">
                <Field label="Name" htmlFor="en"><Input id="en" value={cur.name} onChange={(e) => setDraft({ ...cur, name: e.target.value })} /></Field>
                <Field label="Status" htmlFor="es"><Select id="es" value={cur.status} onChange={(e) => setDraft({ ...cur, status: e.target.value })}><option value="active">Active</option><option value="archived">Archived</option></Select></Field>
                <Field label="Hypothesis" htmlFor="eh" className="md:col-span-2"><Textarea id="eh" rows={2} value={cur.hypothesis} onChange={(e) => setDraft({ ...cur, hypothesis: e.target.value })} /></Field>
                <Field label="Description" htmlFor="ed"><Textarea id="ed" rows={3} value={cur.description} onChange={(e) => setDraft({ ...cur, description: e.target.value })} /></Field>
                <Field label="Notes" htmlFor="eno"><Textarea id="eno" rows={3} value={cur.notes} onChange={(e) => setDraft({ ...cur, notes: e.target.value })} /></Field>
                <Field label="Tags (comma-separated)" htmlFor="et" className="md:col-span-2"><Input id="et" value={cur.tags.join(", ")} onChange={(e) => setDraft({ ...cur, tags: e.target.value.split(",").map((x: string) => x.trim()).filter(Boolean) })} /></Field>
              </CardBody>
            </Card>
            <Notice tone="info" title={`${exp.trial_count} trials recorded`}>All strategies and RL seeds evaluated under this experiment count as trials. The Deflated Sharpe Ratio of later backtests is adjusted for this count — report it alongside any “best” result.</Notice>
            <Card>
              <CardHeader title="Backtests in this experiment" description="Out-of-sample Sharpe by strategy" />
              <DataTable rows={exp.backtests} rowKey={(r: any) => r.id} onRowClick={(r: any) => nav(`/app/backtests/${r.id}`)} empty={<EmptyState title="No backtests linked yet" />}
                columns={[
                  { key: "n", header: "Backtest", cell: (r: any) => <span className="text-sm">#{r.id} {r.name}</span> },
                  { key: "s", header: "Status", cell: (r: any) => <StatusBadge status={r.status} /> },
                  { key: "d", header: "Data", cell: (r: any) => <Badge tone={r.data_mode === "demo" ? "demo" : "info"}>{r.data_mode}</Badge> },
                  ...strategies.map((s) => ({ key: s, header: s, align: "right" as const, cell: (r: any) => <span className="num text-xs">{r.headline?.[s] ? `${fixed(r.headline[s].sharpe)} · ${pct(r.headline[s].cumulative_return, 0)}` : "—"}</span> })),
                ]} />
            </Card>
          </div>
        ) : <Card><EmptyState title="Select or create an experiment" /></Card>}
      </div>
      <Dialog open={creating} onOpenChange={setCreating} title="New experiment" footer={<Button onClick={() => create.mutate()} loading={create.isPending} disabled={!form.name}>Create</Button>}>
        <div className="space-y-3">
          <Field label="Name" htmlFor="xn"><Input id="xn" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Hypothesis" htmlFor="xh"><Textarea id="xh" value={form.hypothesis} onChange={(e) => setForm({ ...form, hypothesis: e.target.value })} /></Field>
        </div>
      </Dialog>
      <ConfirmDialog open={del} onOpenChange={setDel} title="Delete experiment?" description="Linked backtests are kept but unlinked." destructive confirmLabel="Delete" onConfirm={() => remove.mutate()} loading={remove.isPending} />
    </div>
  );
}
