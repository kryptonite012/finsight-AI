import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BellPlus, BellRing, Check, Pencil, Play, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { date, titleCase } from "@/lib/format";
import { Card, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox, Field, Input, Select } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { Dialog, Switch } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";
import { SymbolPicker } from "@/components/market/SymbolPicker";
import { useSymbol } from "@/lib/market";

const TYPES: Record<string, { label: string; symbol?: boolean; threshold?: string; portfolio?: boolean }> = {
  price_above: { label: "Price crosses above", symbol: true, threshold: "Price level" },
  price_below: { label: "Price crosses below", symbol: true, threshold: "Price level" },
  price_move_pct: { label: "Large daily move", symbol: true, threshold: "Absolute move %" },
  credibility_change: { label: "New suspect/contradicted news", symbol: true },
  misinformation_cluster: { label: "Misinformation cluster (symbol optional)", symbol: true, threshold: "Minimum low-credibility items in 48 h" },
  sentiment_shift: { label: "Sentiment shift", symbol: true, threshold: "Polarity change (0–2)" },
  drawdown: { label: "Portfolio drawdown", portfolio: true, threshold: "Drawdown %" },
  provider_failure: { label: "Data provider failure" },
  model_failure: { label: "Model / job failure" },
  backtest_complete: { label: "Backtest completed" },
  training_complete: { label: "Training completed" },
};

const blank = { id: null as number | null, name: "", alert_type: "price_above", symbol_id: "" as any, portfolio_id: "" as any, threshold: "" as any, channels: ["in_app"], enabled: true, cooldown_minutes: 60 };

export default function AlertsPage() {
  const [sp] = useSearchParams();
  const q = useQuery({ queryKey: ["alerts"], queryFn: () => api("/alerts") });

  const pfs = useQuery({ queryKey: ["portfolios"], queryFn: () => api("/portfolios") });
  const [form, setForm] = useState<any>(null);
  useEffect(() => { if (sp.get("symbol")) setForm({ ...blank, symbol_id: Number(sp.get("symbol")), name: "Price alert" }); }, [sp]);
  const save = useAction(() => {
    const body = { ...form, symbol_id: form.symbol_id || null, portfolio_id: form.portfolio_id || null, threshold: form.threshold === "" ? null : Number(form.threshold) };
    delete body.id;
    return form.id ? api(`/alerts/${form.id}`, { method: "PUT", body }) : api("/alerts", { method: "POST", body });
  }, { success: "Alert saved", invalidate: [["alerts"]], onSuccess: () => setForm(null) });
  const del = useAction((id: number) => api(`/alerts/${id}`, { method: "DELETE" }), { success: "Alert deleted", invalidate: [["alerts"]] });
  const toggle = useAction((r: any) => api(`/alerts/${r.id}`, { method: "PUT", body: { name: r.name, alert_type: r.alert_type, symbol_id: r.symbol_id, portfolio_id: r.portfolio_id, threshold: r.threshold, channels: r.channels, cooldown_minutes: r.cooldown_minutes, enabled: !r.enabled } }), { invalidate: [["alerts"]] });
  const evaluate = useAction(() => api("/alerts/evaluate", { method: "POST" }), { success: (r: any) => `${r.triggered} alert(s) triggered`, invalidate: [["alerts"], ["notifications"]] });
  const ack = useAction((id: number) => api(`/alerts/events/${id}/ack`, { method: "POST" }), { invalidate: [["alerts"]] });
  // Hooks must run on every render (before any early return); the form is null until "New alert" is opened.
  const formSym = useSymbol(form?.symbol_id ? Number(form.symbol_id) : null);
  if (q.isLoading) return <LoadingBlock rows={8} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const t = form ? TYPES[form.alert_type] : null;
  return (
    <div className="space-y-4">
      <PageHeader title="Alerts" description="Condition alerts are evaluated by the worker every minute; event alerts fire when jobs finish. Delivery history is recorded per channel."
        actions={<><Button variant="secondary" onClick={() => evaluate.mutate()} loading={evaluate.isPending}><Play /> Evaluate now</Button><Button onClick={() => setForm({ ...blank })}><BellPlus /> New alert</Button></>} />
      <Card>
        <CardHeader title="Alert rules" />
        <DataTable rows={q.data.rules} rowKey={(r: any) => r.id} empty={<EmptyState icon={<BellRing />} title="No alert rules" action={<Button size="sm" onClick={() => setForm({ ...blank })}>Create alert</Button>} />}
          columns={[
            { key: "n", header: "Name", cell: (r: any) => <span className="text-sm font-medium">{r.name}</span> },
            { key: "t", header: "Condition", cell: (r: any) => <span className="text-xs">{TYPES[r.alert_type]?.label ?? r.alert_type}{r.symbol_id ? ` · ${r.ticker ?? `#${r.symbol_id}`}` : ""}{r.threshold != null ? ` · ${r.threshold}` : ""}</span> },
            { key: "c", header: "Channels", cell: (r: any) => r.channels.map((c: string) => <Badge key={c} className="mr-1">{c}</Badge>) },
            { key: "l", header: "Last triggered", cell: (r: any) => <span className="text-xs">{r.last_triggered_at ? date(r.last_triggered_at, true) : "never"}</span> },
            { key: "e", header: "Enabled", cell: (r: any) => <Switch checked={r.enabled} onCheckedChange={() => toggle.mutate(r)} label="" id={`al-${r.id}`} /> },
            { key: "a", header: "", align: "right", cell: (r: any) => (
              <div className="flex justify-end gap-1">
                <Button size="icon-sm" variant="ghost" aria-label="Edit" onClick={() => setForm({ ...r, symbol_id: r.symbol_id ?? "", portfolio_id: r.portfolio_id ?? "", threshold: r.threshold ?? "" })}><Pencil /></Button>
                <Button size="icon-sm" variant="ghost" aria-label="Delete" onClick={() => del.mutate(r.id)}><Trash2 /></Button>
              </div>) },
          ]} />
      </Card>
      <Card>
        <CardHeader title="Delivery history" description="Email is shown as skipped unless the server has email delivery configured." />
        <DataTable rows={q.data.events} rowKey={(r: any) => r.id} empty={<EmptyState title="No alerts triggered yet" />}
          columns={[
            { key: "t", header: "Time", cell: (r: any) => <span className="text-xs">{date(r.triggered_at, true)}</span> },
            { key: "m", header: "Message", cell: (r: any) => <span className="text-sm">{r.message}</span> },
            { key: "d", header: "Delivery", cell: (r: any) => r.delivery.map((d: any) => <Badge key={d.channel} tone={d.status === "delivered" ? "positive" : "neutral"} className="mr-1">{d.channel}: {d.status}</Badge>) },
            { key: "a", header: "", align: "right", cell: (r: any) => r.acknowledged ? <span className="text-xs text-muted-foreground">acknowledged</span> : <Button size="sm" variant="ghost" onClick={() => ack.mutate(r.id)}><Check /> Ack</Button> },
          ]} />
      </Card>
      <Dialog open={!!form} onOpenChange={(o) => !o && setForm(null)} title={form?.id ? "Edit alert" : "New alert"}
        footer={<Button onClick={() => save.mutate()} loading={save.isPending} disabled={!form?.name}>Save alert</Button>}>
        {form && (
          <div className="space-y-3">
            <Field label="Name" htmlFor="an"><Input id="an" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
            <Field label="Type" htmlFor="at"><Select id="at" value={form.alert_type} onChange={(e) => setForm({ ...form, alert_type: e.target.value })}>
              {Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</Select></Field>
            {t?.symbol && <Field label="Symbol" htmlFor="as" hint="Price alerts on listed stocks use live quotes during market hours (fires at most once per session).">
              <SymbolPicker id="as" value={formSym.data ?? null} onChange={(s) => setForm({ ...form, symbol_id: s.id })} /></Field>}
            {t?.portfolio && <Field label="Portfolio" htmlFor="ap"><Select id="ap" value={form.portfolio_id} onChange={(e) => setForm({ ...form, portfolio_id: Number(e.target.value) })}>
              <option value="">Select…</option>{pfs.data?.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>}
            {t?.threshold && <Field label={t.threshold} htmlFor="ath"><Input id="ath" type="number" step="any" value={form.threshold} onChange={(e) => setForm({ ...form, threshold: e.target.value })} /></Field>}
            <Field label="Cooldown (minutes)" htmlFor="ac"><Input id="ac" type="number" value={form.cooldown_minutes} onChange={(e) => setForm({ ...form, cooldown_minutes: Number(e.target.value) })} /></Field>
            <div className="flex gap-4">
              {["in_app", "email"].map((c) => <Checkbox key={c} id={`ch-${c}`} label={titleCase(c)} checked={form.channels.includes(c)}
                onChange={(v) => setForm({ ...form, channels: v ? [...form.channels, c] : form.channels.filter((x: string) => x !== c) })} />)}
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
