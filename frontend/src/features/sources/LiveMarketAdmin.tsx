import { useRef, useState } from "react";
import { Building2, CloudDownload, RefreshCw, Upload } from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { date } from "@/lib/format";
import { useMarketStatus } from "@/lib/market";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/form";
import { KV } from "@/components/ui/page";

function UploadButton({ label, onFile, busy, accept }: { label: string; onFile: (f: File) => void; busy: boolean; accept: string }) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <input ref={ref} type="file" accept={accept} className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ""; }} />
      <Button size="sm" variant="secondary" loading={busy} onClick={() => ref.current?.click()}><Upload /> {label}</Button>
    </>
  );
}

/** Admin controls for the NSE/BSE universe and official end-of-day prices, including file uploads for blocked hosts. */
export function LiveMarketAdmin() {
  const st = useMarketStatus();
  const [busy, setBusy] = useState<string | null>(null);
  const [bhavExch, setBhavExch] = useState("NSE");
  const sync = useAction(() => api("/market/universe/sync", { method: "POST" }), { success: "Company sync queued (also imports the last 5 sessions of closes)", invalidate: [["market"], ["sources"]] });
  const eod = useAction(() => api("/market/eod/import", { method: "POST", body: { sessions: 5 } }), { success: "Official close import queued", invalidate: [["sources"]] });
  const upload = async (path: string, fields: Record<string, string>, f: File, key: string) => {
    const form = new FormData();
    Object.entries(fields).forEach(([k, v]) => form.append(k, v));
    form.append("file", f);
    setBusy(key);
    try {
      const r: any = await api(path, { method: "POST", form });
      toast.success(r.active_equities != null ? `${r.rows} rows read · ${r.created} new companies · ${r.active_equities} active` : `${r.inserted} closes stored (${r.matched} matched, ${r.unmatched} unmatched)`);
      st.refetch();
    } catch (e) {
      toast.error("Upload failed", { description: errorMessage(e) });
    } finally {
      setBusy(null);
    }
  };
  const u = st.data?.universe;
  return (
    <Card>
      <CardHeader title="Live market data (NSE & BSE)" icon={<Building2 />}
        description="The worker syncs listed companies daily and imports official closes every evening. If this server cannot reach the exchanges, upload the official files here." />
      <CardBody className="space-y-4">
        <KV cols={3} items={[
          ["Active listed companies", u ? u.equities.toLocaleString("en-IN") : "—"],
          ["With a price", u ? u.with_price.toLocaleString("en-IN") : "—"],
          ["Last official close", u?.last_official_close ? date(u.last_official_close) : "not loaded"],
        ]} />
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => sync.mutate()} loading={sync.isPending}><RefreshCw /> Sync companies now</Button>
          <Button size="sm" variant="secondary" onClick={() => eod.mutate()} loading={eod.isPending}><CloudDownload /> Import last 5 sessions</Button>
        </div>
        <div className="space-y-2 rounded-md border border-dashed p-3">
          <p className="text-xs font-medium">Manual upload (official files)</p>
          <div className="flex flex-wrap items-center gap-2">
            <UploadButton label="NSE EQUITY_L.csv" accept=".csv" busy={busy === "nse"} onFile={(f) => upload("/market/universe/upload", { kind: "nse" }, f, "nse")} />
            <UploadButton label="BSE scrip list" accept=".csv,.json" busy={busy === "bse"} onFile={(f) => upload("/market/universe/upload", { kind: "bse" }, f, "bse")} />
            <span className="mx-1 h-5 w-px bg-border" />
            <Select aria-label="Bhavcopy exchange" value={bhavExch} onChange={(e) => setBhavExch(e.target.value)} className="h-8 w-24 text-xs">
              <option value="NSE">NSE</option><option value="BSE">BSE</option>
            </Select>
            <UploadButton label="Bhavcopy (.csv / .zip)" accept=".csv,.zip,.CSV" busy={busy === "bhav"} onFile={(f) => upload("/market/eod/upload", { exchange: bhavExch }, f, "bhav")} />
          </div>
          <p className="text-[11px] text-muted-foreground">NSE: nseindia.com → Market Data → Securities available for trading (EQUITY_L.csv) and the daily CM bhavcopy (UDiFF).
            BSE: bseindia.com → List of scrips (Equity, Active) and the daily equity bhavcopy. Files are parsed with the same validators as automatic downloads.</p>
        </div>
      </CardBody>
    </Card>
  );
}
