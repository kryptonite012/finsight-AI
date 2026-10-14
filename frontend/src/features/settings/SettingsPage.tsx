import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { KeyRound, Monitor, Moon, Save, Sun } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction, usePreferences, useSavePreferences } from "@/lib/hooks";
import { useTheme, type Theme } from "@/lib/theme";
import type { Preferences } from "@/lib/types";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/form";
import { ErrorState, LoadingBlock, Notice } from "@/components/ui/feedback";
import { Switch, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { KV, PageHeader } from "@/components/ui/page";
import { cn } from "@/lib/utils";

export default function SettingsPage() {
  const { user, setUser } = useAuth();
  const { theme, setTheme } = useTheme();
  const prefs = usePreferences();
  const savePrefs = useSavePreferences();
  const [p, setP] = useState<Preferences | null>(null);
  const [name, setName] = useState(user?.full_name ?? "");
  const [pw, setPw] = useState({ current: "", next: "", confirm: "" });
  const sched = useQuery({ queryKey: ["cost-schedules"], queryFn: () => api("/portfolios/cost-schedules") });
  const wls = useQuery({ queryKey: ["watchlists"], queryFn: () => api("/watchlists") });
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api("/data-sources/status") });
  useEffect(() => { if (prefs.data) setP(prefs.data); }, [prefs.data]);
  const saveProfile = useAction(() => api("/auth/me", { method: "PATCH", body: { full_name: name } }), { success: "Profile updated", onSuccess: (u: any) => setUser(u) });
  const changePw = useAction(() => api("/auth/password", { method: "POST", body: { current_password: pw.current, new_password: pw.next } }), {
    success: (r: any) => r.message, onSuccess: () => setPw({ current: "", next: "", confirm: "" }),
  });
  if (prefs.isLoading || !p) return <LoadingBlock rows={10} />;
  if (prefs.error) return <ErrorState error={prefs.error} />;
  const set = <K extends keyof Preferences>(k: K, v: Preferences[K]) => setP({ ...p, [k]: v });
  const chooseTheme = (t: Theme) => { setTheme(t); set("theme", t); savePrefs.mutate({ theme: t }); };
  const save = () => savePrefs.mutate(p);
  const num = (k: keyof Preferences, label: string, step = 0.05, hint?: string) => (
    <Field label={label} htmlFor={k} hint={hint}><Input id={k} type="number" step={step} value={(p[k] as any) ?? ""} onChange={(e) => set(k, (e.target.value === "" ? null : Number(e.target.value)) as any)} /></Field>
  );
  return (
    <div className="space-y-4">
      <PageHeader title="Settings" description="Preferences are validated and stored on the server." actions={<Button onClick={save} loading={savePrefs.isPending}><Save /> Save settings</Button>} />
      <Tabs defaultValue="profile">
        <TabsList>
          <TabsTrigger value="profile">Profile & security</TabsTrigger><TabsTrigger value="appearance">Appearance</TabsTrigger>
          <TabsTrigger value="market">Market & data</TabsTrigger><TabsTrigger value="risk">Risk & credibility</TabsTrigger>
          <TabsTrigger value="costs">Costs & portfolio</TabsTrigger><TabsTrigger value="notify">Notifications</TabsTrigger><TabsTrigger value="api">API providers</TabsTrigger>
        </TabsList>
        <TabsContent value="profile">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card><CardHeader title="Profile" /><CardBody className="space-y-3">
              <KV cols={1} items={[["Email", user?.email], ["Role", user?.role], ["Member since", user?.created_at?.slice(0, 10)], ["Demo account", user?.is_demo ? "yes" : "no"]]} />
              <Field label="Full name" htmlFor="fn"><Input id="fn" value={name} onChange={(e) => setName(e.target.value)} /></Field>
              <Button size="sm" onClick={() => saveProfile.mutate()} loading={saveProfile.isPending}>Update profile</Button>
            </CardBody></Card>
            <Card><CardHeader title="Change password" icon={<KeyRound />} /><CardBody className="space-y-3">
              <Field label="Current password" htmlFor="cp"><Input id="cp" type="password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></Field>
              <Field label="New password" htmlFor="np" hint="10+ characters with letters and digits"><Input id="np" type="password" autoComplete="new-password" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} /></Field>
              <Field label="Confirm new password" htmlFor="np2" error={pw.confirm && pw.confirm !== pw.next ? "Passwords do not match" : undefined}><Input id="np2" type="password" value={pw.confirm} onChange={(e) => setPw({ ...pw, confirm: e.target.value })} /></Field>
              <Button size="sm" onClick={() => changePw.mutate()} loading={changePw.isPending} disabled={!pw.current || pw.next.length < 10 || pw.next !== pw.confirm}>Change password</Button>
              <p className="text-[11px] text-muted-foreground">Changing your password signs out all other sessions.</p>
            </CardBody></Card>
          </div>
        </TabsContent>
        <TabsContent value="appearance">
          <Card><CardBody>
            <div className="grid gap-3 sm:grid-cols-3">
              {([["dark", "Dark terminal", <Moon key="d" />], ["light", "Light (brightness mode)", <Sun key="l" />], ["system", "Follow system", <Monitor key="s" />]] as const).map(([k, l, icon]) => (
                <button key={k} type="button" onClick={() => chooseTheme(k)} aria-pressed={theme === k}
                  className={cn("rounded-lg border p-4 text-left transition-colors", theme === k ? "border-primary bg-primary/5" : "hover:bg-muted/40")}>
                  <div className={cn("mb-3 h-16 rounded-md border", k === "light" ? "bg-[#f5f8fb]" : k === "dark" ? "bg-[#0a0f1c]" : "bg-gradient-to-r from-[#0a0f1c] to-[#f5f8fb]")} />
                  <p className="flex items-center gap-2 text-sm font-medium [&_svg]:size-4">{icon}{l}</p>
                </button>
              ))}
            </div>
            <div className="mt-4"><Switch id="ct" checked={p.compact_tables} onCheckedChange={(v) => set("compact_tables", v)} label="Compact tables" /></div>
          </CardBody></Card>
        </TabsContent>
        <TabsContent value="market">
          <Card><CardBody className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="Default market" htmlFor="dm"><Select id="dm" value={p.default_market} onChange={(e) => set("default_market", e.target.value as any)}><option value="demo">Demo (synthetic)</option><option value="real">Real (imported EOD)</option></Select></Field>
            <Field label="Default benchmark" htmlFor="db"><Input id="db" value={p.default_benchmark} onChange={(e) => set("default_benchmark", e.target.value)} /></Field>
            <Field label="Default watchlist" htmlFor="dw"><Select id="dw" value={p.default_watchlist_id ?? ""} onChange={(e) => set("default_watchlist_id", e.target.value ? Number(e.target.value) : null)}>
              <option value="">None</option>{wls.data?.map((w: any) => <option key={w.id} value={w.id}>{w.name}</option>)}</Select></Field>
            {num("refresh_interval_seconds", "UI refresh interval (s)", 5, "15–3600 s")}
          </CardBody></Card>
        </TabsContent>
        <TabsContent value="risk">
          <Card><CardBody className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {num("max_position_weight", "Max position weight")}{num("cash_reserve", "Cash reserve")}{num("max_turnover", "Max turnover (blank = none)")}{num("half_life_days", "News half-life (days)", 0.5)}
            </div>
            <div className="rounded-lg border p-3">
              <Switch id="ge" checked={p.gate_enabled} onCheckedChange={(v) => set("gate_enabled", v)} label="Credibility exposure gate enabled for AI decisions" />
              <div className="mt-3 grid gap-3 sm:grid-cols-4">{num("c_low", "c_low")}{num("c_high", "c_high")}{num("g_min", "g_min")}{num("c_no_news", "c when no news")}</div>
              <p className="mt-2 text-[11px] text-muted-foreground">g = clip((c̄ − c_low)/(c_high − c_low), g_min, 1). The server rejects c_high ≤ c_low.</p>
            </div>
          </CardBody></Card>
        </TabsContent>
        <TabsContent value="costs">
          <Card><CardBody className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Field label="Default cost schedule" htmlFor="cs" className="lg:col-span-2"><Select id="cs" value={p.cost_schedule} onChange={(e) => set("cost_schedule", e.target.value)}>
              {sched.data?.map((s: any) => <option key={s.name} value={s.name}>{s.name} — {s.description}</option>)}</Select></Field>
            {num("slippage_bps", "Slippage (bps)", 1)}{num("default_capital", "Default paper capital (₹)", 10000)}
            <div className="sm:col-span-2 lg:col-span-3">
              {sched.data?.find((s: any) => s.name === p.cost_schedule)?.versions.map((v: any) => (
                <p key={v.version} className="num text-[11px] text-muted-foreground">{v.version} ({v.effective_from} → {v.effective_to ?? "present"}): STT {v.stt_buy * 100}%/{v.stt_sell * 100}% · stamp {v.stamp_buy * 100}% · exch {v.exchange_txn * 100}% · SEBI {v.sebi_fee * 100}% · GST {v.gst_rate * 100}%</p>))}
            </div>
          </CardBody></Card>
        </TabsContent>
        <TabsContent value="notify">
          <Card><CardBody className="space-y-3">
            <Switch id="ni" checked={p.notify_in_app} onCheckedChange={(v) => set("notify_in_app", v)} label="In-app notifications" />
            <Switch id="ne" checked={p.notify_email} onCheckedChange={(v) => set("notify_email", v)} label="Email notifications (requires server email configuration)" />
            <Notice tone="info">Email delivery is not configured on this server; alert history will show email as skipped.</Notice>
          </CardBody></Card>
        </TabsContent>
        <TabsContent value="api">
          <Card><CardBody className="space-y-3">
            <Notice tone="info" title="API keys are server-side only">For security, provider keys are set as environment variables on the server (see .env.example) and are never sent to or stored in the browser. This table shows configuration status only.</Notice>
            <ul className="divide-y text-sm">{sources.data?.filter((s: any) => s.requires_credentials).map((s: any) => (
              <li key={s.key} className="flex items-center justify-between py-2"><span>{s.name}</span><span className={s.configured ? "text-positive" : "text-muted-foreground"}>{s.configured ? "configured" : "not configured"}</span></li>))}</ul>
          </CardBody></Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
