export interface User {
  id: number;
  email: string;
  full_name: string;
  role: "user" | "analyst" | "admin";
  is_demo: boolean;
  email_verified: boolean;
  created_at: string;
  last_login_at?: string | null;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface SymbolOut {
  id: number;
  ticker: string;
  exchange: string;
  name: string;
  sector: string;
  currency: string;
  asset_type: "equity" | "index";
  is_demo: boolean;
}

export interface Quote {
  symbol: SymbolOut;
  available: boolean;
  price?: number;
  trade_date?: string;
  change_pct?: number | null;
  previous_close?: number | null;
  volume?: number | null;
  provider?: string;
  freshness?: string;
  is_demo?: boolean;
  reason?: string;
}

export interface NewsRow {
  id: number;
  title: string;
  summary: string;
  publisher: string;
  url: string | null;
  published_at: string | null;
  first_seen_at: string;
  is_demo: boolean;
  is_duplicate: boolean;
  cluster_size: number;
  tickers: string[];
  credibility: { status: string; score: number | null; predicted: number | null; evidence_status: string; confidence_level: string; calibrated: boolean } | null;
  sentiment: { label: string; polarity: number; is_fallback: boolean } | null;
}

export interface JobRef {
  job_id: number;
  status: string;
  resource_id?: number | null;
}

export interface Preferences {
  theme: "dark" | "light" | "system";
  default_market: "demo" | "real";
  default_benchmark: string;
  default_watchlist_id: number | null;
  refresh_interval_seconds: number;
  max_position_weight: number;
  cash_reserve: number;
  max_turnover: number | null;
  gate_enabled: boolean;
  c_low: number;
  c_high: number;
  g_min: number;
  c_no_news: number;
  half_life_days: number;
  cost_schedule: string;
  slippage_bps: number;
  notify_in_app: boolean;
  notify_email: boolean;
  default_capital: number;
  compact_tables: boolean;
}
