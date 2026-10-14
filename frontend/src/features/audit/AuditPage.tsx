import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Ban } from "lucide-react";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { date } from "@/lib/format";
import { Card, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox, Input, Select } from "@/components/ui/form";
import { Badge, ErrorState, Progress, StatusBadge } from "@/components/ui/feedback";
import { Tabs, TabsContent, TabsList, TabsTrigger, Tip } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";

export default function AuditPage() {
  const { user } = useAuth();
  const [sp] = useSearchParams();
  const [page, setPage] = useState(1);
  const [jobPage, setJobPage] = useState(1);
  const [action, setAction] = useState("");
  const [outcome, setOutcome] = useState("");
  const [all, setAll] = useState(false);
  const logs = useQuery({ queryKey: ["audit", page, action, outcome, all], placeholderData: keepPreviousData,
    queryFn: () => api("/audit-logs", { query: { page, page_size: 30, action, outcome, all_users: all } }) });
  const jobs = useQuery({ queryKey: ["jobs", "history", jobPage], placeholderData: keepPreviousData, queryFn: () => api("/jobs", { query: { page: jobPage, page_size: 25 } }) });
  const cancel = useAction((id: number) => api(`/jobs/${id}/cancel`, { method: "POST" }), { success: "Cancellation requested", invalidate: [["jobs"]] });
  return (
    <div className="space-y-4">
      <PageHeader title="Audit Logs" description="Security- and research-relevant actions with request IDs, plus the history of your background jobs." />
      <Tabs defaultValue={sp.get("tab") ?? "audit"}>
        <TabsList><TabsTrigger value="audit">Audit trail</TabsTrigger><TabsTrigger value="jobs">Background jobs</TabsTrigger></TabsList>
        <TabsContent value="audit">
          <Card>
            <CardHeader title="Audit events" actions={<>
              <Input aria-label="Action prefix" placeholder="action prefix, e.g. auth" value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }} className="w-56" />
              <Select aria-label="Outcome" value={outcome} onChange={(e) => { setOutcome(e.target.value); setPage(1); }} className="w-36"><option value="">All outcomes</option><option value="success">Success</option><option value="failure">Failure</option></Select>
              {user?.role === "admin" && <Checkbox id="all" label="All users" checked={all} onChange={setAll} />}
            </>} />
            {logs.error ? <ErrorState error={logs.error} /> : (
              <DataTable loading={logs.isLoading} rows={logs.data?.items} rowKey={(r: any) => r.id} dense
                page={logs.data ? { page, pages: logs.data.pages, total: logs.data.total, onPage: setPage } : undefined}
                columns={[
                  { key: "t", header: "Time", cell: (r: any) => <span className="text-xs">{date(r.at, true)}</span> },
                  { key: "a", header: "Action", cell: (r: any) => <span className="num text-xs">{r.action}</span> },
                  { key: "r", header: "Resource", cell: (r: any) => <span className="text-xs">{r.resource_type ? `${r.resource_type}:${r.resource_id}` : "—"}</span> },
                  { key: "o", header: "Outcome", cell: (r: any) => <Badge tone={r.outcome === "success" ? "positive" : "negative"}>{r.outcome}</Badge> },
                  { key: "u", header: "User", hideOnMobile: true, cell: (r: any) => <span className="num text-xs">{r.user_id ?? "—"}</span> },
                  { key: "i", header: "IP · request", hideOnMobile: true, cell: (r: any) => <span className="num text-[10px] text-muted-foreground">{r.ip} · {r.request_id.slice(0, 10)}</span> },
                  { key: "d", header: "Details", cell: (r: any) => Object.keys(r.details ?? {}).length ? <Tip content={<pre className="text-[10px]">{JSON.stringify(r.details, null, 1)}</pre>}><span className="cursor-help text-xs underline decoration-dotted">view</span></Tip> : "" },
                ]} />
            )}
          </Card>
        </TabsContent>
        <TabsContent value="jobs">
          <Card>
            <DataTable loading={jobs.isLoading} rows={jobs.data?.items} rowKey={(r: any) => r.id}
              page={jobs.data ? { page: jobPage, pages: jobs.data.pages, total: jobs.data.total, onPage: setJobPage } : undefined}
              columns={[
                { key: "i", header: "Job", cell: (r: any) => <div><p className="text-sm">#{r.id} {r.title}</p><p className="num text-[10px] text-muted-foreground">{r.type} · {r.resource_ref}</p></div> },
                { key: "s", header: "Status", cell: (r: any) => <div className="w-32 space-y-1"><StatusBadge status={r.status} />{r.status === "running" && <Progress value={r.progress} />}</div> },
                { key: "st", header: "Stage / error", cell: (r: any) => <span className={`text-xs ${r.error ? "text-negative" : "text-muted-foreground"}`}>{r.error ?? r.stage}</span> },
                { key: "t", header: "Created → finished", hideOnMobile: true, cell: (r: any) => <span className="text-xs">{date(r.created_at, true)}{r.finished_at ? ` → ${date(r.finished_at, true)}` : ""}</span> },
                { key: "a", header: "", align: "right", cell: (r: any) => ["queued", "running"].includes(r.status) ? <Button size="sm" variant="ghost" onClick={() => cancel.mutate(r.id)}><Ban /> Cancel</Button> : null },
              ]} />
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
