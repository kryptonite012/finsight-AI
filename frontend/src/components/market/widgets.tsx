import { ExternalLink, Radio } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { useEffect, useRef } from "react";
import { createChart, ColorType, CrosshairMode, LineStyle, type UTCTimestamp } from "lightweight-charts";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { ago, date } from "@/lib/format";
import { changeTone, istTime, price, signedPct, symbolHref, useIndices, useMarketStatus, type Quote } from "@/lib/market";
import { Badge, CredibilityBadge, SentimentBadge } from "@/components/ui/feedback";
import { Tip } from "@/components/ui/overlay";

export function MarketStatusPill({ className }: { className?: string }) {
  const { data } = useMarketStatus();
  if (!data) return null;
  const tone = data.state === "open" ? "bg-positive" : data.state === "pre_open" ? "bg-warning" : "bg-muted-foreground";
  return (
    <Tip content={<span>NSE/BSE cash market, 09:15–15:30 IST. {data.state !== "open" && <>Next open {istTime(data.next_open, true)} IST.</>}
      {!data.holiday_calendar_loaded && " Exchange holiday calendar not loaded: holidays may show as trading days."}</span>}>
      <span className={cn("inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium", className)}>
        <span className={cn("h-1.5 w-1.5 rounded-full", tone, data.state === "open" && "animate-pulse")} />
        {data.label}
      </span>
    </Tip>
  );
}

/** Headline index strip (NIFTY 50, SENSEX, BANK NIFTY…), refreshed every 15 s while the market is open. */
export function TickerStrip() {
  const { data, isError } = useIndices("headline");
  const items = (data?.items ?? []).filter((q) => q.available);
  if (isError || !items.length) return null;
  return (
    <div className="flex items-center gap-1 overflow-x-auto border-b bg-card/40 px-3 py-1.5 text-xs md:px-5" aria-label="Market indices">
      <MarketStatusPill className="mr-2 shrink-0" />
      {items.map((q) => (
        <Link key={q.symbol_id} to={`/app/stocks/${q.symbol_id}`} className="flex shrink-0 items-baseline gap-1.5 rounded px-2 py-0.5 hover:bg-muted/60">
          <span className="font-medium text-muted-foreground">{q.name.replace("NIFTY FINANCIAL SERVICES", "FINNIFTY")}</span>
          <span className="num font-semibold">{price(q.price)}</span>
          <span className={cn("num", changeTone(q.change_pct))}>{signedPct(q.change_pct)}</span>
        </Link>
      ))}
      <Tip content={data?.label ?? ""}><span className="ml-auto hidden shrink-0 items-center gap-1 text-[10px] text-muted-foreground lg:inline-flex"><Radio className="size-3" />
        {items[0]?.as_of ? `as of ${istTime(items[0].as_of)} IST` : ""}</span></Tip>
    </div>
  );
}

export function ChangeText({ q, className, abs }: { q?: Partial<Quote> | null; className?: string; abs?: boolean }) {
  if (!q?.available) return <span className="text-muted-foreground">—</span>;
  return (
    <span className={cn("num", changeTone(q.change_pct), className)}>
      {abs && q.change != null ? <>{q.change > 0 ? "+" : ""}{price(q.change)} ({signedPct(q.change_pct)})</> : signedPct(q.change_pct)}
    </span>
  );
}

export function FreshnessNote({ q }: { q?: Partial<Quote> | null }) {
  if (!q?.available) return <span className="text-xs text-muted-foreground">No price yet</span>;
  return (
    <Tip content={<span>{q.kind === "eod" ? "Official closing price from the exchange bhavcopy." :
      "Intraday quote from an unofficial public source; it may be delayed. Shown with the exchange timestamp."}<br />Source: {q.source} · fetched {ago(q.retrieved_at)}</span>}>
      <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
        {q.kind === "eod" ? <Badge>Official close</Badge> : <Badge tone="info">Live · may be delayed</Badge>}
        {q.kind === "eod" ? date(q.as_of) : `${istTime(q.as_of, true)} IST`}
      </span>
    </Tip>
  );
}

/** Intraday line chart with the previous close as a dashed reference. */
export function IntradayChart({ bars, prevClose, height = 320, showTime = true }: { bars: { t: number; close: number; volume?: number | null }[]; prevClose?: number | null; height?: number; showTime?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const { resolved } = useTheme();
  useEffect(() => {
    if (!ref.current || !bars.length) return;
    const dark = resolved === "dark";
    const grid = dark ? "#192131" : "#e1e7ef";
    const chart = createChart(ref.current, {
      height,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: dark ? "#93a0b4" : "#5b687d", fontSize: 11 },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      rightPriceScale: { borderColor: grid },
      timeScale: { borderColor: grid, timeVisible: showTime, secondsVisible: false },
      localization: { timeFormatter: (t: number) => new Date(t * 1000).toLocaleString("en-IN", { timeZone: "UTC", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) },
      crosshair: { mode: CrosshairMode.Magnet },
    });
    const last = bars[bars.length - 1].close;
    const up = prevClose == null || last >= prevClose;
    const color = up ? (dark ? "#3ecf8e" : "#168a52") : (dark ? "#f06a6a" : "#cf2f2f");
    // IST offset so the time axis reads in exchange time
    const shift = 5.5 * 3600;
    const area = chart.addAreaSeries({ lineColor: color, topColor: `${color}55`, bottomColor: `${color}05`, lineWidth: 2, priceLineVisible: true });
    area.setData(bars.map((b) => ({ time: (b.t + shift) as UTCTimestamp, value: b.close })));
    if (prevClose != null) {
      area.createPriceLine({ price: prevClose, color: dark ? "#8b93a7" : "#6b7280", lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: "Prev close" });
    }
    const vol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol", color: dark ? "rgba(139,147,167,0.3)" : "rgba(107,114,128,0.25)" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.85, bottom: 0 } });
    vol.setData(bars.filter((b) => b.volume != null).map((b) => ({ time: (b.t + shift) as UTCTimestamp, value: b.volume as number })));
    chart.timeScale().fitContent();
    const ro = new ResizeObserver(() => ref.current && chart.applyOptions({ width: ref.current.clientWidth }));
    ro.observe(ref.current);
    return () => { ro.disconnect(); chart.remove(); };
  }, [bars, prevClose, height, resolved, showTime]);
  return <div ref={ref} className="w-full" style={{ height }} role="img" aria-label="Intraday price chart" />;
}

export interface NewsItemT {
  id: number; title: string; summary?: string; publisher: string; url?: string | null; published_at?: string | null; first_seen_at: string;
  credibility_status?: string | null; sentiment?: string | null; polarity?: number | null;
}

export function NewsList({ items, compact, empty }: { items: NewsItemT[]; compact?: boolean; empty?: string }) {
  const nav = useNavigate();
  if (!items.length) return <p className="px-4 py-8 text-center text-sm text-muted-foreground">{empty ?? "No headlines yet."}</p>;
  return (
    <ul className="divide-y">
      {items.map((n) => (
        <li key={n.id} className="group px-4 py-3 hover:bg-muted/30">
          <div className="flex items-start justify-between gap-3">
            <button type="button" className="min-w-0 text-left" onClick={() => nav(`/app/news?article=${n.id}`)}>
              <p className={cn("font-medium leading-snug group-hover:text-primary", compact ? "text-sm" : "text-[15px]")}>{n.title}</p>
              {!compact && n.summary && n.summary !== n.title && <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{n.summary}</p>}
            </button>
            {n.url && /^https?:\/\//i.test(n.url) && (
              <a href={n.url} target="_blank" rel="noopener noreferrer nofollow" aria-label="Open source article"
                className="mt-0.5 shrink-0 rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"><ExternalLink className="size-3.5" /></a>
            )}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
            <span className="font-medium text-foreground/80">{n.publisher}</span>
            <span>· {ago(n.published_at ?? n.first_seen_at)}</span>
            <CredibilityBadge status={n.credibility_status} />
            <SentimentBadge label={n.sentiment ?? undefined} />
          </div>
        </li>
      ))}
    </ul>
  );
}

export function QuoteRowLink({ q }: { q: Quote & { id?: number } }) {
  return (
    <Link to={symbolHref(q)} className="flex items-center justify-between gap-3 px-4 py-2 hover:bg-muted/40">
      <span className="min-w-0">
        <span className="num block text-sm font-semibold">{q.ticker}</span>
        <span className="block truncate text-[11px] text-muted-foreground">{q.name}</span>
      </span>
      <span className="shrink-0 text-right">
        <span className="num block text-sm">{price(q.price)}</span>
        <ChangeText q={q} className="text-[11px]" />
      </span>
    </Link>
  );
}
