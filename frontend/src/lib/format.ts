const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const inr2 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const num = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });

export const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

export function money(v: unknown, decimals = false, currency = "INR") {
  if (!isNum(v)) return "—";
  if (currency !== "INR") return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(v);
  return (decimals ? inr2 : inr).format(v);
}

export function compactMoney(v: unknown) {
  if (!isNum(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1e7) return `₹${(v / 1e7).toFixed(2)} Cr`;
  if (a >= 1e5) return `₹${(v / 1e5).toFixed(2)} L`;
  return inr.format(v);
}

export function pct(v: unknown, digits = 2, signed = false) {
  if (!isNum(v)) return "—";
  const s = (v * 100).toFixed(digits) + "%";
  return signed && v > 0 ? `+${s}` : s;
}

export function fixed(v: unknown, digits = 2) {
  return isNum(v) ? v.toFixed(digits) : "—";
}

export function number(v: unknown) {
  return isNum(v) ? num.format(v) : "—";
}

export function date(v: string | null | undefined, withTime = false) {
  if (!v) return "—";
  const d = new Date(v.length === 10 ? `${v}T00:00:00` : v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toLocaleString("en-IN", withTime
    ? { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" }
    : { day: "2-digit", month: "short", year: "numeric" });
}

export function ago(v: string | null | undefined) {
  if (!v) return "never";
  const s = (Date.now() - new Date(v).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export function toneOf(v: unknown): "positive" | "negative" | "neutral" {
  if (!isNum(v) || Math.abs(v) < 1e-12) return "neutral";
  return v > 0 ? "positive" : "negative";
}

export function titleCase(s: string) {
  return s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
