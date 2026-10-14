import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, download, errorMessage, setAccessToken } from "@/lib/api";
import { compactMoney, money, pct, toneOf } from "@/lib/format";
import { seriesColor, isDashed } from "@/lib/utils";
import { mockFetch } from "./utils";

afterEach(() => {
  vi.unstubAllGlobals();
  setAccessToken(null);
});

describe("format", () => {
  it("formats INR with Indian grouping and compact crore/lakh", () => {
    expect(money(1234567)).toBe("₹12,34,567");
    expect(compactMoney(25_000_000)).toBe("₹2.50 Cr");
    expect(compactMoney(250_000)).toBe("₹2.50 L");
    expect(money(null)).toBe("—");
  });
  it("formats percentages and tone", () => {
    expect(pct(0.1234)).toBe("12.34%");
    expect(pct(0.05, 1, true)).toBe("+5.0%");
    expect(toneOf(-0.1)).toBe("negative");
    expect(toneOf(0)).toBe("neutral");
  });
});

describe("chart colours", () => {
  it("are fixed per entity and placebos are dashed with parent hue", () => {
    expect(seriesColor("rule_based", "dark")).toBe(seriesColor("rule_based_placebo", "dark"));
    expect(seriesColor("ppo_credibility", "light")).not.toBe(seriesColor("ppo_credibility", "dark"));
    expect(isDashed("rule_based_placebo")).toBe(true);
    expect(isDashed("rule_based")).toBe(false);
  });
});

describe("api client", () => {
  it("attaches the bearer token and parses JSON", async () => {
    const { calls } = mockFetch({ "/auth/me": { id: 1 } });
    setAccessToken("abc");
    expect(await api("/auth/me")).toEqual({ id: 1 });
    expect((calls[0].init?.headers as Record<string, string>).Authorization).toBe("Bearer abc");
  });

  it("refreshes once on 401 and retries the request", async () => {
    let n = 0;
    mockFetch({
      "/portfolios": () => (n++ === 0 ? { status: 401, body: { error: { code: "token_expired", message: "expired" } } } : { body: [{ id: 7 }] }),
      "POST /auth/refresh": { access_token: "new", user: { id: 1 } },
    });
    setAccessToken("old");
    expect(await api("/portfolios")).toEqual([{ id: 7 }]);
  });

  it("raises ApiError with request id and validation details", async () => {
    mockFetch({ "POST /backtests": { status: 422, body: { error: { code: "validation_error", message: "Request validation failed", details: [{ loc: ["body", "name"], msg: "required" }], request_id: "rid1" } } } });
    const err = await api("/backtests", { method: "POST", body: {} }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.requestId).toBe("rid1");
    expect(errorMessage(err)).toContain("name: required");
  });

  it("downloads a file using the server-provided filename", async () => {
    mockFetch({ "/reports/3/download": { body: { ok: true }, headers: { "content-disposition": 'attachment; filename="finsight_report_3.pdf"' } } });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    expect(await download("/reports/3/download", { format: "pdf" })).toBe("finsight_report_3.pdf");
    expect(click).toHaveBeenCalled();
  });
});

describe("market helpers", () => {
  it("formats signed changes and percentages", async () => {
    const m = await import("@/lib/market");
    expect(m.signedPct(0.0123)).toBe("+1.23%");
    expect(m.signedPct(-0.005)).toBe("-0.50%");
    expect(m.signedPct(null)).toBe("—");
    expect(m.changeTone(0.01)).toBe("text-positive");
    expect(m.changeTone(-0.01)).toBe("text-negative");
    expect(m.changeTone(0)).toBe("text-muted-foreground");
    expect(m.compactNum(2_50_00_000)).toBe("2.50 Cr");
    expect(m.compactNum(1_50_000)).toBe("1.50 L");
  });
  it("lists NSE first and routes real symbols to the live stock page", async () => {
    const m = await import("@/lib/market");
    expect(m.exchangesOf({ listed_on: ["BSE", "NSE"], exchange: "NSE" })).toEqual(["NSE", "BSE"]);
    expect(m.exchangesOf({ listed_on: [], exchange: "BSE" })).toEqual(["BSE"]);
    expect(m.symbolHref({ id: 7, is_demo: false, exchange: "NSE" })).toBe("/app/stocks/7");
    expect(m.symbolHref({ id: 7, is_demo: true, exchange: "DEMO" })).toBe("/app/market?symbol=7");
    expect(m.symbolHref({ symbol_id: 9, exchange: "USER-3" })).toBe("/app/market?symbol=9");
  });
});
