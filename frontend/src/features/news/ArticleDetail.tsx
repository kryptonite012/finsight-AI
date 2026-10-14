import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, BookmarkCheck, ExternalLink, FileSearch, Flag, ShieldAlert } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { date, fixed, pct, titleCase } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, CredibilityBadge, DemoBadge, ErrorState, EvidenceBadge, LoadingBlock, Notice, SentimentBadge, StatusBadge } from "@/components/ui/feedback";
import { KV } from "@/components/ui/page";
import { CredibilityMeter } from "@/components/charts";
import { cn } from "@/lib/utils";

export function SourceLink({ url, isDemo, children }: { url: string | null; isDemo?: boolean; children?: React.ReactNode }) {
  if (!url) return <span className="text-xs text-muted-foreground">no URL provided</span>;
  // feeds are untrusted: only ever link to http(s) pages (never javascript:/data: URLs)
  if (!/^https?:\/\//i.test(url)) return <span className="text-xs text-muted-foreground" title={url}>unsupported link</span>;
  if (isDemo || url.includes("demo.finsight.local")) {
    return <span className="text-xs text-muted-foreground" title={url}>{children ?? "source"} <Badge tone="demo">synthetic link — no real page</Badge></span>;
  }
  return <a href={url} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-1 text-xs text-primary hover:underline">{children ?? "Open source"} <ExternalLink className="size-3" /></a>;
}

function Contribution({ items }: { items: any[] }) {
  const max = Math.max(0.0001, ...items.map((i) => Math.abs(i.contribution)));
  return (
    <ul className="space-y-1.5">
      {items.slice(0, 10).map((i) => (
        <li key={i.feature} className="grid grid-cols-[1fr_120px_56px] items-center gap-2 text-xs">
          <span className="truncate" title={i.feature}>{i.feature.replace("term:", "“") + (i.feature.startsWith("term:") ? "”" : "")}</span>
          <span className="relative h-2 rounded bg-muted">
            <span className={cn("absolute top-0 h-2 rounded", i.contribution >= 0 ? "left-1/2 bg-info" : "right-1/2 bg-warning")}
              style={{ width: `${(Math.abs(i.contribution) / max) * 50}%` }} />
            <span className="absolute left-1/2 top-[-2px] h-3 w-px bg-border" />
          </span>
          <span className="num text-right">{i.contribution > 0 ? "+" : ""}{i.contribution.toFixed(2)}</span>
        </li>
      ))}
    </ul>
  );
}

function FeedbackForm({ articleId }: { articleId: number }) {
  const [label, setLabel] = useState("credible");
  const [comment, setComment] = useState("");
  const [url, setUrl] = useState("");
  const send = useAction(() => api(`/news/${articleId}/feedback`, { method: "POST", body: { analyst_label: label, comment, evidence_url: url || null } }), {
    success: (r: any) => r.note ?? "Feedback submitted for review", invalidate: [["news", "detail", String(articleId)]], onSuccess: () => { setComment(""); setUrl(""); },
  });
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Your label" htmlFor="fb-label">
          <Select id="fb-label" value={label} onChange={(e) => setLabel(e.target.value)}>
            <option value="credible">Credible</option><option value="misleading">Misleading</option><option value="fabricated">Fabricated</option><option value="unsure">Unsure</option>
          </Select>
        </Field>
        <Field label="Evidence URL (optional)" htmlFor="fb-url"><Input id="fb-url" type="url" placeholder="https://…" value={url} onChange={(e) => setUrl(e.target.value)} /></Field>
      </div>
      <Field label="Comment" htmlFor="fb-c"><Textarea id="fb-c" value={comment} onChange={(e) => setComment(e.target.value)} placeholder="What does the evidence show?" /></Field>
      <Button size="sm" onClick={() => send.mutate()} loading={send.isPending}><Flag /> Submit for review</Button>
      <p className="text-[11px] text-muted-foreground">Feedback is stored with the original prediction and model version, reviewed by an analyst, and only used through a controlled retraining run.</p>
    </div>
  );
}

export function ArticleDetail({ id }: { id: number }) {
  const { user } = useAuth();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["news", "detail", String(id)], queryFn: () => api(`/news/${id}`) });
  const save = useAction(() => api(`/news/${id}/save`, { method: q.data?.saved ? "DELETE" : "POST" }), {
    success: () => (q.data?.saved ? "Removed from saved" : "Saved"), invalidate: [["news"]],
  });
  const reanalyze = useAction(() => api(`/news/${id}/reanalyze`, { method: "POST" }), { success: "Re-analysed", onSuccess: () => qc.invalidateQueries({ queryKey: ["news"] }) });
  if (q.isLoading) return <LoadingBlock rows={10} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const { article: a, credibility: c, sentiment: s } = q.data;
  return (
    <div className="space-y-5">
      <div>
        <div className="mb-2 flex flex-wrap items-center gap-1.5">
          {a.is_demo && !a.user_submitted && <DemoBadge />}
          {a.user_submitted && <Badge tone="info">user submitted · private</Badge>}
          <CredibilityBadge status={c?.status} />
          <EvidenceBadge status={c?.evidence_status} />
          <SentimentBadge label={s?.label} polarity={s?.polarity} />
          {a.cluster_size > 1 && <Badge tone="warning">{a.cluster_size}× syndicated</Badge>}
          {a.duplicate_of_id && <Badge tone="warning">near-duplicate of #{a.duplicate_of_id}</Badge>}
        </div>
        <h2 className="text-lg font-semibold leading-snug">{a.title}</h2>
        <p className="mt-1 text-xs text-muted-foreground">{a.publisher} · <SourceLink url={a.url} isDemo={a.is_demo && !a.user_submitted} /></p>
        <p className="mt-3 whitespace-pre-line text-sm leading-relaxed text-foreground/90">{a.body || <em className="text-muted-foreground">No body text (headline only).</em>}</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" onClick={() => save.mutate()} loading={save.isPending}>{q.data.saved ? <BookmarkCheck /> : <Bookmark />}{q.data.saved ? "Saved" : "Save"}</Button>
          {(user?.role === "admin" || user?.role === "analyst") && <Button size="sm" variant="ghost" onClick={() => reanalyze.mutate()} loading={reanalyze.isPending}>Re-run pipeline</Button>}
        </div>
      </div>

      {q.data.warnings.map((w: string) => <Notice key={w} tone="warning" icon={<ShieldAlert />}>{w}</Notice>)}

      <section className="grid gap-4 md:grid-cols-2">
        <div className="rounded-lg border p-4">
          <p className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Credibility (separate quantities)</p>
          {c ? (
            <>
              <CredibilityMeter value={c.predicted_credibility} uncertainty={c.uncertainty} calibrated={c.model_is_calibrated} />
              <div className="mt-3">
                <KV cols={1} items={[
                  ["Status", <CredibilityBadge key="s" status={c.status} />],
                  ["0–100 score", c.credibility_score ?? <span className="text-muted-foreground">not shown (uncalibrated)</span>],
                  ["Evidence status", <EvidenceBadge key="e" status={c.evidence_status} />],
                  ["Evidence support (−1…1)", fixed(c.evidence_support_score)],
                  ["Verification coverage", pct(c.verification_coverage, 0)],
                  ["Source reputation prior", c.source_reputation ?? "none configured"],
                  ["Confidence · uncertainty", `${c.confidence_level} · ${fixed(c.uncertainty)}`],
                  ["Gate weight c_k (heuristic)", fixed(c.aggregate_confidence)],
                  ["Model", <span key="m" className="text-xs">{c.model_name} {c.model_version}</span>],
                  ["Trained on", <span key="t" className="text-xs">{c.model_trained_on || "—"}</span>],
                ]} />
              </div>
            </>
          ) : <p className="text-sm text-muted-foreground">Not assessed yet.</p>}
        </div>
        <div className="rounded-lg border p-4">
          <p className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Financial sentiment (tone only)</p>
          {s ? (
            <>
              <div className="space-y-2">
                {(["p_positive", "p_neutral", "p_negative"] as const).map((k) => (
                  <div key={k} className="grid grid-cols-[70px_1fr_44px] items-center gap-2 text-xs">
                    <span>{k.slice(2)}</span>
                    <span className="h-2 rounded bg-muted"><span className={cn("block h-2 rounded", k === "p_positive" ? "bg-info" : k === "p_negative" ? "bg-warning" : "bg-muted-foreground/50")} style={{ width: `${s[k] * 100}%` }} /></span>
                    <span className="num text-right">{(s[k] * 100).toFixed(0)}%</span>
                  </div>
                ))}
              </div>
              <div className="mt-3"><KV cols={1} items={[["Polarity (p+ − p−)", fixed(s.polarity, 3)], ["Model", <span key="m" className="text-xs">{s.model_name}{s.is_fallback ? " (fallback)" : ""}</span>]]} /></div>
              {s.explanation?.matched_terms?.length > 0 && <p className="mt-2 text-[11px] text-muted-foreground">Matched terms: {s.explanation.matched_terms.map((t: any) => t.token).join(", ")}</p>}
            </>
          ) : <p className="text-sm text-muted-foreground">No sentiment.</p>}
          <p className="mt-3 text-[11px] text-muted-foreground">A negative article can be genuine and a positive one fabricated — sentiment never implies truthfulness.</p>
        </div>
      </section>

      <section>
        <p className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground"><FileSearch className="size-4" /> Claims & primary-source evidence</p>
        {q.data.evidence.length === 0 && <p className="text-sm text-muted-foreground">No checkable claims were extracted.</p>}
        <div className="space-y-3">
          {q.data.evidence.map((cl: any) => (
            <div key={cl.claim.id} className="rounded-lg border p-3">
              <p className="text-sm">“{cl.claim.text}”</p>
              <div className="mt-1 flex flex-wrap gap-1.5 text-[11px]">
                <Badge>{titleCase(cl.claim.type)}</Badge><Badge>{cl.claim.polarity}</Badge>
                {cl.claim.quantities.map((qq: any, i: number) => <Badge key={i} tone="info">{qq.raw} → {qq.value} {qq.unit}</Badge>)}
              </div>
              {cl.matches.length === 0 ? <p className="mt-2 text-xs text-muted-foreground">No relevant document retrieved — insufficient evidence (not proof of falsity).</p> : (
                <ul className="mt-2 space-y-2">
                  {cl.matches.map((m: any) => (
                    <li key={m.evidence_id} className="rounded-md bg-muted/40 p-2 text-xs">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone={m.stance === "supports" ? "positive" : m.stance === "contradicts" ? "negative" : "neutral"}>{m.stance}</Badge>
                        <span className="font-medium">{m.title}</span>
                        <span className="text-muted-foreground">· {m.authority} · {date(m.published_at, true)}</span>
                      </div>
                      <p className="mt-1 text-muted-foreground">“{m.snippet}”</p>
                      <p className="mt-1 text-muted-foreground">relevance {fixed(m.relevance)} · numbers {m.numeric_match} · {m.direct ? "direct" : "indirect"} · first seen {date(m.first_seen_at, true)} · {m.method}</p>
                      <SourceLink url={m.url} isDemo={m.is_demo}>Open filing</SourceLink>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </div>
      </section>

      {c?.explanation?.contributions?.length > 0 && (
        <section className="rounded-lg border p-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Model explanation</p>
          <p className="mb-3 mt-1 text-[11px] text-muted-foreground">{c.explanation.method}. Positive pushes toward “credible”. Descriptive attribution, not causal.</p>
          <Contribution items={c.explanation.contributions} />
          <p className="mt-2 text-[11px] text-muted-foreground">{c.explanation.status_rule}</p>
        </section>
      )}

      <section className="grid gap-4 md:grid-cols-2">
        <div className="rounded-lg border p-4">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Provenance</p>
          <KV cols={1} items={[
            ["Published (publisher)", date(a.published_at, true)],
            ["First seen by FinSight", date(a.first_seen_at, true)],
            ["Ingested", date(a.ingested_at, true)],
            ["Retrieval", a.retrieval_method],
            ["Source key", a.source_key],
            ["Content hash", <span key="h" className="text-[10px]">{a.content_hash.slice(0, 20)}…</span>],
            ["Pipeline", a.pipeline_version],
            ["Linked tickers", q.data.tickers.map((t: any) => `${t.ticker} (${t.relevance})`).join(", ") || "none"],
          ]} />
        </div>
        <div className="rounded-lg border p-4">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Assessment history</p>
          <ul className="space-y-1 text-xs">
            {q.data.assessment_history.map((h: any) => (
              <li key={h.id} className="flex items-center justify-between gap-2"><span>{date(h.as_of, true)}</span><span className="flex gap-1"><CredibilityBadge status={h.status} /><EvidenceBadge status={h.evidence_status} /></span></li>
            ))}
          </ul>
          <p className="mt-2 text-[11px] text-muted-foreground">Backtests use the latest assessment whose as-of time precedes each decision cutoff.</p>
          {q.data.related_announcements.length > 0 && (
            <>
              <p className="mb-1 mt-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Related announcements</p>
              <ul className="space-y-1 text-xs">{q.data.related_announcements.map((r: any) => <li key={r.id}>{date(r.published_at)} · {r.title}</li>)}</ul>
            </>
          )}
        </div>
      </section>

      {q.data.duplicates.length > 0 && (
        <section className="rounded-lg border p-4">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Duplicates / syndication cluster</p>
          <ul className="space-y-1 text-xs">{q.data.duplicates.map((d: any) => <li key={d.id}>{d.is_original ? <Badge tone="primary">original</Badge> : <Badge>copy</Badge>} {d.publisher} · {date(d.first_seen_at, true)}</li>)}</ul>
          <p className="mt-2 text-[11px] text-muted-foreground">Each cluster counts once in total in the aggregated signal (weight 1/cluster size).</p>
        </section>
      )}

      <section className="rounded-lg border p-4">
        <p className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Analyst feedback</p>
        {q.data.my_feedback.length > 0 && (
          <ul className="mb-3 space-y-1 text-xs">{q.data.my_feedback.map((f: any) => <li key={f.id}>You labelled “{f.analyst_label}” · <StatusBadge status={f.review_status} /> · {date(f.created_at)}</li>)}</ul>
        )}
        <FeedbackForm articleId={a.id} />
      </section>
    </div>
  );
}
