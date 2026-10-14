import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { isNum } from "./format";

export interface Quote {
  symbol_id: number;
  ticker: string;
  name: string;
  exchange: string;
  asset_type: string;
  sector?: string;
  is_demo?: boolean;
  available: boolean;
  price?: number;
  prev_close?: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  change?: number | null;
  change_pct?: number | null;
  volume?: number | null;
  value_traded?: number | null;
  week52_high?: number | null;
  week52_low?: number | null;
  as_of?: string;
  retrieved_at?: string;
  source?: string;
  kind?: "delayed" | "eod";
  freshness?: string;
  group?: string;
}

export interface MarketStatus {
  state: "open" | "pre_open" | "closed" | "holiday";
  label: string;
  is_open: boolean;
  now_ist: string;
  next_open: string;
  last_session_date: string;
  holiday_calendar_loaded: boolean;
  universe: { equities: number; with_price: number; last_official_close: string | null };
  live_quotes_enabled: boolean;
}

export function useMarketStatus() {
  return useQuery<MarketStatus>({ queryKey: ["market", "status"], queryFn: () => api("/market/status"), refetchInterval: 60_000, staleTime: 20_000 });
}

/** Poll faster while the market is open; prices barely change otherwise. */
export function useLiveInterval(fastMs = 15_000, slowMs = 300_000) {
  const { data } = useMarketStatus();
  return data?.state === "open" || data?.state === "pre_open" ? fastMs : slowMs;
}

export function useIndices(group: "headline" | "all" | "broad" | "sectoral" = "headline") {
  const interval = useLiveInterval();
  return useQuery<{ items: Quote[]; label: string }>({
    queryKey: ["market", "indices", group],
    queryFn: () => api("/market/indices", { query: { group } }),
    refetchInterval: interval,
    staleTime: 10_000,
  });
}

export function useLiveQuotes(ids: number[]) {
  const interval = useLiveInterval();
  const key = ids.slice().sort((a, b) => a - b).join(",");
  return useQuery<Quote[]>({
    queryKey: ["market", "live-quotes", key],
    queryFn: () => api("/market/live-quotes", { query: { symbol_ids: key } }),
    enabled: ids.length > 0,
    refetchInterval: interval,
  });
}

export function changeTone(v: unknown): string {
  if (!isNum(v) || Math.abs(v) < 1e-12) return "text-muted-foreground";
  return v > 0 ? "text-positive" : "text-negative";
}

export function signed(v: unknown, digits = 2) {
  if (!isNum(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

export function signedPct(v: unknown, digits = 2) {
  if (!isNum(v)) return "—";
  return `${v > 0 ? "+" : ""}${(v * 100).toFixed(digits)}%`;
}

export function price(v: unknown, digits = 2) {
  if (!isNum(v)) return "—";
  return v.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function compactNum(v: unknown) {
  if (!isNum(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1e7) return `${(v / 1e7).toFixed(2)} Cr`;
  if (a >= 1e5) return `${(v / 1e5).toFixed(2)} L`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)} K`;
  return v.toFixed(0);
}

export function istTime(v?: string | null, withDate = false) {
  if (!v) return "—";
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toLocaleString("en-IN", withDate
    ? { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" }
    : { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });
}

/** Where a symbol's main page lives: real listed symbols get the live stock page, demo/user symbols the explorer. */
export function symbolHref(s: { id?: number; symbol_id?: number; is_demo?: boolean; exchange?: string }) {
  const id = s.symbol_id ?? s.id;
  return s.is_demo || s.exchange?.startsWith("USER-") ? `/app/market?symbol=${id}` : `/app/stocks/${id}`;
}

/** One symbol by id (for pickers that only hold an id, e.g. from the URL). */
export function useSymbol(id: number | null | undefined) {
  return useQuery({ queryKey: ["market", "symbol", id], queryFn: () => api(`/market/symbols/${id}`), enabled: !!id, staleTime: 600_000 });
}

/** Exchanges a company trades on, NSE first. */
export function exchangesOf(s: { listed_on?: string[]; exchange: string }) {
  const l = s.listed_on?.length ? [...s.listed_on] : [s.exchange];
  return l.sort((a, b) => (a === "NSE" ? -1 : b === "NSE" ? 1 : a.localeCompare(b)));
}
