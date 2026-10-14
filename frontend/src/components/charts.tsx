import { useEffect, useMemo, useRef, type ReactNode } from "react";
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { createChart, ColorType, CrosshairMode, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import { useTheme } from "@/lib/theme";
import { cn, isDashed, paletteAt, seriesColor } from "@/lib/utils";
import { date as fmtDate } from "@/lib/format";

function useAxis() {
  const { resolved } = useTheme();
  const dark = resolved === "dark";
  // hex values: lightweight-charts cannot parse space-separated hsl()
  return {
    theme: resolved,
    grid: dark ? "#192131" : "#e1e7ef",
    axis: dark ? "#93a0b4" : "#5b687d",
    tooltipBg: dark ? "#131b2b" : "#ffffff",
    border: dark ? "#253046" : "#cfd8e3",
    text: dark ? "#f1f5f9" : "#0f172a",
  };
}

const tick = { fontSize: 11 };

function ChartTooltip({ active, payload, label, format, labels }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md border bg-elevated px-3 py-2 text-xs shadow-xl">
      <p className="mb-1 font-medium text-muted-foreground">{typeof label === "string" && /^\d{4}-\d{2}/.test(label) ? fmtDate(label) : label}</p>
      {payload.filter((p: any) => p.value !== null && p.value !== undefined).map((p: any) => (
        <div key={p.dataKey} className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-foreground/80">
            <span className="h-2 w-2 rounded-full" style={{ background: p.color }} />
            {labels?.[p.dataKey] ?? p.name}
          </span>
          <span className="num font-medium text-foreground">{format ? format(p.value) : p.value}</span>
        </div>
      ))}
    </div>
  );
}

export interface SeriesDef { key: string; label: string; color?: string; dashed?: boolean }

/** Multi-series line chart on a single y-axis with crosshair tooltip and legend. */
export function LineSeriesChart({ data, series, xKey = "date", height = 280, format, yDomain, zeroLine }: {
  data: Record<string, any>[]; series: SeriesDef[]; xKey?: string; height?: number; format?: (v: number) => string;
  yDomain?: [number | string, number | string]; zeroLine?: boolean;
}) {
  const ax = useAxis();
  const labels = Object.fromEntries(series.map((s) => [s.key, s.label]));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        <CartesianGrid stroke={ax.grid} vertical={false} />
        <XAxis dataKey={xKey} tick={{ ...tick, fill: ax.axis }} tickLine={false} axisLine={{ stroke: ax.grid }} minTickGap={40}
          tickFormatter={(v) => (typeof v === "string" && v.length >= 7 ? v.slice(0, 7) : v)} />
        <YAxis tick={{ ...tick, fill: ax.axis }} tickLine={false} axisLine={false} width={64} tickFormatter={format} domain={yDomain ?? ["auto", "auto"]} />
        {zeroLine && <ReferenceLine y={0} stroke={ax.axis} strokeDasharray="3 3" />}
        <Tooltip content={<ChartTooltip format={format} labels={labels} />} cursor={{ stroke: ax.axis, strokeDasharray: "3 3" }} />
        {series.length > 1 && <Legend wrapperStyle={{ fontSize: 11, paddingTop: 6 }} formatter={(v) => <span style={{ color: ax.axis }}>{labels[v] ?? v}</span>} />}
        {series.map((s, i) => (
          <Line key={s.key} type="monotone" dataKey={s.key} name={s.key} stroke={s.color ?? seriesColor(s.key, ax.theme, i)} strokeWidth={2}
            strokeDasharray={(s.dashed ?? isDashed(s.key)) ? "5 4" : undefined} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} connectNulls />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

export function AreaSeriesChart({ data, dataKey, label, height = 200, format, color, negative }: {
  data: Record<string, any>[]; dataKey: string; label: string; height?: number; format?: (v: number) => string; color?: string; negative?: boolean;
}) {
  const ax = useAxis();
  const c = color ?? (negative ? (ax.theme === "dark" ? "#e66767" : "#e34948") : paletteAt(0, ax.theme));
  const id = `g-${dataKey}-${label.replace(/\W/g, "")}`;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id={id} x1="0" y1={negative ? 1 : 0} x2="0" y2={negative ? 0 : 1}>
            <stop offset="0%" stopColor={c} stopOpacity={0.35} />
            <stop offset="100%" stopColor={c} stopOpacity={0.02} />
          </linearGradient>
        </defs>
        <CartesianGrid stroke={ax.grid} vertical={false} />
        <XAxis dataKey="date" tick={{ ...tick, fill: ax.axis }} tickLine={false} axisLine={{ stroke: ax.grid }} minTickGap={40} tickFormatter={(v) => String(v).slice(0, 7)} />
        <YAxis tick={{ ...tick, fill: ax.axis }} tickLine={false} axisLine={false} width={56} tickFormatter={format} />
        <Tooltip content={<ChartTooltip format={format} labels={{ [dataKey]: label }} />} cursor={{ stroke: ax.axis, strokeDasharray: "3 3" }} />
        <Area type="monotone" dataKey={dataKey} name={label} stroke={c} strokeWidth={2} fill={`url(#${id})`} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  );
}

/** Stacked 100% allocation chart (assets + cash). */
export function AllocationChart({ data, keys, height = 240 }: { data: Record<string, any>[]; keys: string[]; height?: number }) {
  const ax = useAxis();
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} stackOffset="expand" margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        <CartesianGrid stroke={ax.grid} vertical={false} />
        <XAxis dataKey="date" tick={{ ...tick, fill: ax.axis }} tickLine={false} minTickGap={40} tickFormatter={(v) => String(v).slice(0, 7)} />
        <YAxis tick={{ ...tick, fill: ax.axis }} tickLine={false} axisLine={false} width={44} tickFormatter={(v) => `${Math.round(v * 100)}%`} />
        <Tooltip content={<ChartTooltip format={(v: number) => `${(v * 100).toFixed(1)}%`} />} />
        <Legend wrapperStyle={{ fontSize: 11 }} />
        {keys.map((k, i) => (
          <Area key={k} type="step" dataKey={k} stackId="1" stroke={ax.tooltipBg} strokeWidth={1}
            fill={k === "CASH" ? (ax.theme === "dark" ? "#4b5568" : "#cbd5e1") : paletteAt(i, ax.theme)} fillOpacity={0.9} isAnimationActive={false} />
        ))}
      </AreaChart>
    </ResponsiveContainer>
  );
}

export function BarSeriesChart({ data, xKey, yKey, label, height = 220, format, colorBySign, color }: {
  data: Record<string, any>[]; xKey: string; yKey: string; label: string; height?: number; format?: (v: number) => string; colorBySign?: boolean; color?: string;
}) {
  const ax = useAxis();
  const pos = ax.theme === "dark" ? "#3987e5" : "#2a78d6";
  const neg = ax.theme === "dark" ? "#d95926" : "#eb6834";
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }} barCategoryGap={2}>
        <CartesianGrid stroke={ax.grid} vertical={false} />
        <XAxis dataKey={xKey} tick={{ ...tick, fill: ax.axis }} tickLine={false} minTickGap={20} />
        <YAxis tick={{ ...tick, fill: ax.axis }} tickLine={false} axisLine={false} width={52} tickFormatter={format} />
        <Tooltip content={<ChartTooltip format={format} labels={{ [yKey]: label }} />} cursor={{ fill: ax.grid, opacity: 0.5 }} />
        <Bar dataKey={yKey} name={label} radius={[4, 4, 0, 0]} isAnimationActive={false}>
          {data.map((d, i) => <Cell key={i} fill={colorBySign ? ((d[yKey] ?? 0) >= 0 ? pos : neg) : color ?? pos} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

/** Monthly return heatmap: diverging (orange = negative, blue = positive, neutral gray midpoint). */
export function MonthlyHeatmap({ returns }: { returns: Record<string, number | null> }) {
  const { resolved } = useTheme();
  const years = useMemo(() => Array.from(new Set(Object.keys(returns).map((k) => k.slice(0, 4)))).sort(), [returns]);
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const color = (v: number | null | undefined) => {
    if (v === null || v === undefined) return "transparent";
    const m = Math.min(1, Math.abs(v) / 0.08);
    const hue = v >= 0 ? (resolved === "dark" ? "57,135,229" : "42,120,214") : (resolved === "dark" ? "217,89,38" : "235,104,52");
    return `rgba(${hue},${0.12 + 0.78 * m})`;
  };
  return (
    <div className="overflow-x-auto">
      <table className="num w-full border-separate border-spacing-[2px] text-[11px]">
        <thead>
          <tr><th className="px-1 text-left font-medium text-muted-foreground">Year</th>{months.map((m) => <th key={m} className="font-medium text-muted-foreground">{m}</th>)}</tr>
        </thead>
        <tbody>
          {years.map((y) => (
            <tr key={y}>
              <td className="pr-2 text-muted-foreground">{y}</td>
              {months.map((_, i) => {
                const k = `${y}-${String(i + 1).padStart(2, "0")}`;
                const v = returns[k];
                return (
                  <td key={k} title={v == null ? `${k}: no data` : `${k}: ${(v * 100).toFixed(2)}%`}
                    className={cn("h-7 min-w-[40px] rounded text-center", v == null && "bg-muted/30 text-muted-foreground/50")} style={{ background: v == null ? undefined : color(v) }}>
                    {v == null ? "" : `${(v * 100).toFixed(1)}`}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-1 text-[11px] text-muted-foreground">Monthly returns in %; orange = negative, blue = positive.</p>
    </div>
  );
}

export function Sparkline({ values, width = 96, height = 28, className }: { values: number[]; width?: number; height?: number; className?: string }) {
  const { resolved } = useTheme();
  if (values.length < 2) return <span className="text-xs text-muted-foreground">—</span>;
  const min = Math.min(...values), max = Math.max(...values);
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * width},${height - 2 - ((v - min) / (max - min || 1)) * (height - 4)}`).join(" ");
  const up = values[values.length - 1] >= values[0];
  const c = up ? (resolved === "dark" ? "#3987e5" : "#2a78d6") : (resolved === "dark" ? "#d95926" : "#eb6834");
  return (
    <svg width={width} height={height} className={className} role="img" aria-label={`Trend ${up ? "up" : "down"}`}>
      <polyline points={pts} fill="none" stroke={c} strokeWidth={1.75} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/** Credibility meter: shows a point estimate (if calibrated) and the uncertainty as a band. */
export function CredibilityMeter({ value, uncertainty, calibrated, label }: { value: number | null; uncertainty?: number; calibrated?: boolean; label?: ReactNode }) {
  const v = value ?? 0;
  const hue = v >= 0.7 ? "hsl(var(--positive))" : v >= 0.4 ? "hsl(var(--warning))" : "hsl(var(--negative))";
  const band = Math.min(0.5, (uncertainty ?? 0) / 2);
  return (
    <div>
      <div className="relative h-2.5 w-full overflow-hidden rounded-full bg-muted" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(v * 100)}>
        <div className="absolute inset-y-0 rounded-full opacity-25" style={{ left: `${Math.max(0, v - band) * 100}%`, width: `${Math.min(1, 2 * band) * 100}%`, background: hue }} />
        <div className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${v * 100}%`, background: hue }} />
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-muted-foreground">
        <span>{label ?? (calibrated ? "Calibrated P(credible)" : "Uncalibrated baseline score")}</span>
        <span className="num">{value === null ? "—" : calibrated ? `${(v * 100).toFixed(0)} / 100` : v.toFixed(2)}</span>
      </div>
    </div>
  );
}

/** TradingView Lightweight Charts candlestick + volume + moving averages. */
export function PriceChart({ bars, height = 380, showSma = true }: { bars: any[]; height?: number; showSma?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const ax = useAxis();
  useEffect(() => {
    if (!ref.current) return;
    const dark = ax.theme === "dark";
    const chart = createChart(ref.current, {
      height,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: ax.axis, fontSize: 11 },
      grid: { vertLines: { color: ax.grid }, horzLines: { color: ax.grid } },
      rightPriceScale: { borderColor: ax.grid },
      timeScale: { borderColor: ax.grid, timeVisible: false },
      crosshair: { mode: CrosshairMode.Normal },
    });
    chartRef.current = chart;
    const up = dark ? "#3987e5" : "#2a78d6";
    const down = dark ? "#d95926" : "#eb6834";
    const toTime = (d: string) => (Date.parse(`${d}T00:00:00Z`) / 1000) as UTCTimestamp;
    const candles = chart.addCandlestickSeries({ upColor: up, downColor: down, borderUpColor: up, borderDownColor: down, wickUpColor: up, wickDownColor: down });
    candles.setData(bars.filter((b) => b.open != null && b.close != null && b.high != null && b.low != null)
      .map((b) => ({ time: toTime(b.date), open: b.open, high: b.high, low: b.low, close: b.close })));
    const vol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol", color: dark ? "rgba(139,147,167,0.35)" : "rgba(107,114,128,0.3)" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    vol.setData(bars.filter((b) => b.volume != null).map((b) => ({ time: toTime(b.date), value: b.volume })));
    if (showSma) {
      const s20 = chart.addLineSeries({ color: dark ? "#c98500" : "#eda100", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
      const s50 = chart.addLineSeries({ color: dark ? "#9085e9" : "#6250d6", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
      // SMAs are computed on adjusted closes; rescale to the as-traded candle basis for display.
      const ratio = (b: any) => (b.adj_close && b.close ? b.close / b.adj_close : 1);
      s20.setData(bars.filter((b) => b.sma_20 != null).map((b) => ({ time: toTime(b.date), value: b.sma_20 * ratio(b) })));
      s50.setData(bars.filter((b) => b.sma_50 != null).map((b) => ({ time: toTime(b.date), value: b.sma_50 * ratio(b) })));
    }
    chart.timeScale().fitContent();
    const ro = new ResizeObserver(() => ref.current && chart.applyOptions({ width: ref.current.clientWidth }));
    ro.observe(ref.current);
    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
    };
  }, [bars, height, ax.theme, ax.axis, ax.grid, showSma]);
  return <div ref={ref} className="w-full" style={{ height }} aria-label="Price chart" role="img" />;
}
