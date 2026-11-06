import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Bot, LifeBuoy, MessageSquarePlus, Search, Send, Star } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { ago, date } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, EmptyState, ErrorState, LoadingBlock, StatusBadge } from "@/components/ui/feedback";
import { Dialog, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { cn } from "@/lib/utils";

function Assistant() {
  const [q, setQ] = useState("");
  const [msgs, setMsgs] = useState<{ role: "user" | "bot"; text: string; articles?: any[] }[]>([
    { role: "bot", text: "Hi! I'm the FinSight help assistant — an automated search over our help center (not a person). Ask about data, credibility, backtests, portfolios or your account." },
  ]);
  const end = useRef<HTMLDivElement>(null);
  // Block body: newer browsers return a Promise from scrollIntoView, which React would treat as a cleanup function.
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs]);
  const ask = useAction((question: string) => api("/support/assistant", { method: "POST", body: { question } }), {
    onSuccess: (r: any) => setMsgs((m) => [...m, { role: "bot", text: r.message, articles: r.articles }]),
  });
  const send = () => {
    if (q.trim().length < 3) return;
    setMsgs((m) => [...m, { role: "user", text: q }]);
    ask.mutate(q);
    setQ("");
  };
  return (
    <Card className="flex h-[520px] flex-col">
      <CardHeader title="Help assistant" icon={<Bot />} description="Automated help-center search · answers come from documented articles" />
      <div className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
        {msgs.map((m, i) => (
          <div key={i} className={cn("flex", m.role === "user" ? "justify-end" : "justify-start")}>
            <div className={cn("max-w-[85%] rounded-lg px-3 py-2 text-sm", m.role === "user" ? "bg-primary text-primary-foreground" : "border bg-muted/40")}>
              {m.text}
              {m.articles && m.articles.length > 1 && <p className="mt-2 text-[11px] text-muted-foreground">Related: {m.articles.slice(1).map((a) => a.title).join(" · ")}</p>}
            </div>
          </div>
        ))}
        {ask.isPending && <p className="text-xs text-muted-foreground">Searching the help center…</p>}
        <div ref={end} />
      </div>
      <div className="flex gap-2 border-t p-3">
        <Input aria-label="Ask a question" placeholder="e.g. How do I upload a CSV?" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()} />
        <Button onClick={send} aria-label="Send"><Send /></Button>
      </div>
    </Card>
  );
}

function TicketThread({ id }: { id: number }) {
  const { user } = useAuth();
  const q = useQuery({ queryKey: ["support", "ticket", id], queryFn: () => api(`/support/tickets/${id}`), refetchInterval: 20000 });
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const reply = useAction(() => api(`/support/tickets/${id}/messages`, { method: "POST", body: { body, internal } }), {
    invalidate: [["support"]], onSuccess: () => setBody(""),
  });
  const update = useAction((b: any) => api(`/support/tickets/${id}`, { method: "PATCH", body: b }), { success: "Ticket updated", invalidate: [["support"]] });
  if (q.isLoading) return <LoadingBlock rows={6} />;
  if (q.error) return <ErrorState error={q.error} />;
  const t = q.data;
  const isAgent = user?.role === "admin" && t.user_id !== user?.id;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2"><span className="num text-sm font-semibold">{t.reference}</span><StatusBadge status={t.status} /><Badge>{t.category}</Badge><Badge tone={t.priority === "high" ? "warning" : "neutral"}>{t.priority}</Badge></div>
      <ul className="space-y-3">{t.messages.map((m: any) => (
        <li key={m.id} className={cn("rounded-lg border p-3", m.author_role === "agent" && "border-primary/40 bg-primary/5", m.author_role === "assistant" && "border-dashed", m.internal && "border-warning/40 bg-warning/5")}>
          <p className="mb-1 text-[11px] text-muted-foreground">{m.author_role === "customer" ? "You / customer" : m.author_role === "agent" ? "Support team" : "Automated suggestion"}{m.internal ? " · internal note" : ""} · {date(m.created_at, true)}</p>
          <p className="whitespace-pre-line text-sm">{m.body}</p>
        </li>))}</ul>
      {t.status !== "closed" && (
        <div className="space-y-2">
          <Textarea aria-label="Reply" placeholder="Write a reply…" value={body} onChange={(e) => setBody(e.target.value)} />
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={() => reply.mutate()} loading={reply.isPending} disabled={!body.trim()}><Send /> Send</Button>
            {isAgent && <label className="flex items-center gap-1.5 text-xs"><input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} /> Internal note</label>}
            {isAgent ? (
              <Select aria-label="Status" value={t.status} onChange={(e) => update.mutate({ status: e.target.value })} className="w-36"><option value="open">Open</option><option value="pending">Pending</option><option value="resolved">Resolved</option><option value="closed">Closed</option></Select>
            ) : t.status !== "resolved" ? <Button size="sm" variant="secondary" onClick={() => update.mutate({ status: "resolved" })}>Mark resolved</Button> : null}
          </div>
        </div>
      )}
      {t.user_id === user?.id && (t.status === "resolved" || t.status === "closed") && (
        <div className="flex items-center gap-1"><span className="mr-2 text-xs text-muted-foreground">Rate our support:</span>
          {[1, 2, 3, 4, 5].map((n) => <button key={n} type="button" aria-label={`${n} stars`} onClick={() => update.mutate({ satisfaction: n })}><Star className={cn("size-5", (t.satisfaction ?? 0) >= n ? "fill-warning text-warning" : "text-muted-foreground")} /></button>)}</div>
      )}
    </div>
  );
}

export default function SupportPage() {
  const { user } = useAuth();
  const [sp, setSp] = useSearchParams();
  const [kbq, setKbq] = useState("");
  const [art, setArt] = useState<any>(null);
  const [newOpen, setNewOpen] = useState(false);
  const [form, setForm] = useState({ subject: "", category: "data", priority: "normal", message: "" });
  const [scope, setScope] = useState<"mine" | "all">("mine");
  const kb = useQuery({ queryKey: ["support", "kb", kbq], queryFn: () => api("/support/articles", { query: { q: kbq } }) });
  const tickets = useQuery({ queryKey: ["support", "tickets", scope], queryFn: () => api("/support/tickets", { query: { scope, page_size: 50 } }) });
  const create = useAction(() => api("/support/tickets", { method: "POST", body: form }), {
    success: (r: any) => `Ticket ${r.reference} created`, invalidate: [["support"]], onSuccess: (r: any) => { setNewOpen(false); setForm({ subject: "", category: "data", priority: "normal", message: "" }); setSp({ ticket: String(r.id) }); },
  });
  const ticketId = Number(sp.get("ticket")) || null;
  const categories = Array.from(new Set((kb.data ?? []).map((a: any) => a.category))) as string[];
  return (
    <div className="space-y-4">
      <PageHeader title="Help & Support" description="Search the help center, ask the assistant, or open a ticket with our support team."
        actions={<Button onClick={() => setNewOpen(true)}><MessageSquarePlus /> Contact support</Button>} />
      <Tabs defaultValue={ticketId ? "tickets" : "help"}>
        <TabsList><TabsTrigger value="help">Help center</TabsTrigger><TabsTrigger value="tickets">My tickets{user?.role === "admin" ? " / support desk" : ""}</TabsTrigger></TabsList>
        <TabsContent value="help">
          <div className="grid gap-4 xl:grid-cols-[1fr_420px]">
            <Card>
              <CardHeader title="Knowledge base" icon={<BookOpen />} actions={
                <div className="relative"><Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" /><Input aria-label="Search help" className="w-64 pl-8" placeholder="Search articles…" value={kbq} onChange={(e) => setKbq(e.target.value)} /></div>} />
              <CardBody>
                {kb.isLoading ? <LoadingBlock /> : (kb.data ?? []).length === 0 ? <EmptyState title="No matching articles" description="Try the assistant or contact support." /> : (
                  <div className="space-y-5">{(kbq ? ["Results"] : categories).map((cat) => (
                    <div key={cat}>
                      <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{cat}</p>
                      <div className="grid gap-2 sm:grid-cols-2">{(kb.data ?? []).filter((a: any) => kbq || a.category === cat).map((a: any) => (
                        <button key={a.slug} type="button" onClick={() => setArt(a)} className="rounded-lg border p-3 text-left transition-colors hover:border-primary/40 hover:bg-muted/30">
                          <p className="text-sm font-medium">{a.title}</p><p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{a.body}</p>
                        </button>))}</div>
                    </div>))}</div>
                )}
              </CardBody>
            </Card>
            <Assistant />
          </div>
        </TabsContent>
        <TabsContent value="tickets">
          <div className="grid gap-4 xl:grid-cols-[360px_1fr]">
            <Card>
              <CardHeader title="Tickets" icon={<LifeBuoy />} actions={user?.role === "admin" ? (
                <Select aria-label="Scope" value={scope} onChange={(e) => setScope(e.target.value as any)} className="w-32"><option value="mine">Mine</option><option value="all">All (desk)</option></Select>) : undefined} />
              {tickets.isLoading ? <LoadingBlock /> : (tickets.data?.items ?? []).length === 0 ? <EmptyState title="No tickets" action={<Button size="sm" onClick={() => setNewOpen(true)}>Contact support</Button>} /> : (
                <ul className="divide-y">{tickets.data.items.map((t: any) => (
                  <li key={t.id}><button type="button" onClick={() => setSp({ ticket: String(t.id) })} className={cn("w-full px-4 py-3 text-left hover:bg-muted/40", ticketId === t.id && "bg-primary/5")}>
                    <div className="flex items-center justify-between gap-2"><span className="truncate text-sm font-medium">{t.subject}</span><StatusBadge status={t.status} /></div>
                    <p className="num mt-0.5 text-[11px] text-muted-foreground">{t.reference} · {t.category} · updated {ago(t.updated_at)}</p>
                  </button></li>))}</ul>
              )}
            </Card>
            <Card><CardBody>{ticketId ? <TicketThread id={ticketId} /> : <EmptyState icon={<LifeBuoy />} title="Select a ticket" description="Our team typically replies within one business day. You'll get a notification when they do." />}</CardBody></Card>
          </div>
        </TabsContent>
      </Tabs>
      <Dialog open={!!art} onOpenChange={(o) => !o && setArt(null)} title={art?.title ?? ""} description={art?.category}>
        <p className="text-sm leading-relaxed">{art?.body}</p>
        <div className="mt-4 flex items-center gap-2 text-xs text-muted-foreground">Still need help? <Button size="sm" variant="link" onClick={() => { setArt(null); setForm({ ...form, subject: art.title }); setNewOpen(true); }}>Contact support</Button></div>
      </Dialog>
      <Dialog open={newOpen} onOpenChange={setNewOpen} title="Contact support" description="Describe the issue; include IDs (backtest #, request id) if you have them."
        footer={<Button onClick={() => create.mutate()} loading={create.isPending} disabled={form.subject.length < 3 || form.message.length < 5}>Submit ticket</Button>}>
        <div className="space-y-3">
          <Field label="Subject" htmlFor="ts"><Input id="ts" value={form.subject} onChange={(e) => setForm({ ...form, subject: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Category" htmlFor="tc"><Select id="tc" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
              {["account", "data", "models", "portfolio", "bug", "feature", "other"].map((c) => <option key={c} value={c}>{c}</option>)}</Select></Field>
            <Field label="Priority" htmlFor="tp"><Select id="tp" value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}><option value="low">Low</option><option value="normal">Normal</option><option value="high">High</option></Select></Field>
          </div>
          <Field label="Message" htmlFor="tm"><Textarea id="tm" rows={6} value={form.message} onChange={(e) => setForm({ ...form, message: e.target.value })} /></Field>
        </div>
      </Dialog>
    </div>
  );
}
