import { useState } from "react";
import { Navigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useAuth } from "@/lib/auth";
import { date } from "@/lib/format";
import { Card, CardHeader } from "@/components/ui/card";
import { Select } from "@/components/ui/form";
import { Badge, ErrorState } from "@/components/ui/feedback";
import { Switch } from "@/components/ui/overlay";
import { PageHeader } from "@/components/ui/page";
import { DataTable } from "@/components/ui/data-table";

export default function AdminPage() {
  const { user } = useAuth();
  const [page, setPage] = useState(1);
  const users = useQuery({ queryKey: ["admin", "users", page], queryFn: () => api("/admin/users", { query: { page, page_size: 25 } }), enabled: user?.role === "admin", placeholderData: keepPreviousData });
  const patch = useAction(({ id, body }: { id: number; body: any }) => api(`/admin/users/${id}`, { method: "PATCH", body }), { success: "User updated", invalidate: [["admin"]] });
  if (user?.role !== "admin") return <Navigate to="/app" replace />;
  return (
    <div className="space-y-4">
      <PageHeader title="Admin" description="User roles and access. Analysts can review feedback and activate credibility models; admins also run the support desk." />
      <Card>
        <CardHeader title="Users" />
        {users.error ? <ErrorState error={users.error} /> : (
          <DataTable loading={users.isLoading} rows={users.data?.items} rowKey={(r: any) => r.id}
            page={users.data ? { page, pages: users.data.pages, total: users.data.total, onPage: setPage } : undefined}
            columns={[
              { key: "e", header: "User", cell: (r: any) => <div><p className="text-sm">{r.email}</p><p className="text-[11px] text-muted-foreground">{r.full_name}</p></div> },
              { key: "r", header: "Role", cell: (r: any) => (
                <Select aria-label={`Role for ${r.email}`} value={r.role} disabled={r.id === user.id} onChange={(e) => patch.mutate({ id: r.id, body: { role: e.target.value } })} className="w-32">
                  <option value="user">user</option><option value="analyst">analyst</option><option value="admin">admin</option></Select>) },
              { key: "a", header: "Active", cell: (r: any) => <Switch id={`u-${r.id}`} checked={r.is_active} disabled={r.id === user.id} onCheckedChange={(v) => patch.mutate({ id: r.id, body: { is_active: v } })} /> },
              { key: "d", header: "Flags", cell: (r: any) => r.is_demo ? <Badge tone="demo">demo account</Badge> : null },
              { key: "c", header: "Created · last login", cell: (r: any) => <span className="text-xs">{date(r.created_at)} · {r.last_login_at ? date(r.last_login_at, true) : "never"}</span> },
            ]} />
        )}
      </Card>
    </div>
  );
}
