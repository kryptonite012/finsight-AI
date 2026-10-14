"""Deterministic, versioned SYNTHETIC demonstration dataset.

Everything produced here is fictional: companies (exchange ``DEMO``), prices, news, publishers and
announcements. Records are stored with ``is_demo=True`` and the UI shows a persistent DEMO DATA badge.

Disclosure: the generator deliberately injects (a) a post-news price drift after *genuine* events and
(b) pump-and-revert dynamics after *fabricated* hype stories. This lets the pipeline (credibility filter,
gate, RL) be exercised end to end, but results on this data demonstrate mechanics only — they are not
evidence of real-world predictive power.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pandas as pd

from app.core.timeutil import IST

DEMO_VERSION = "demo-v1.2"
DEMO_SEED = 20240611
DEMO_EXCHANGE = "DEMO"
DEMO_START = date(2021, 1, 4)
DEMO_END = date(2024, 12, 31)
DEMO_HOLIDAYS = [
    "2021-01-26", "2021-08-15", "2021-10-15", "2021-11-04", "2022-01-26", "2022-08-15", "2022-10-05",
    "2022-10-24", "2023-01-26", "2023-08-15", "2023-10-24", "2023-11-13", "2024-01-26", "2024-08-15",
    "2024-10-02", "2024-11-01",
]

COMPANIES = [
    # ticker, name, sector, aliases, beta, idio_vol, cap bucket
    ("AARAVINFRA", "Aarav Infrastructure Ltd (Demo)", "Infrastructure", ["Aarav Infra", "Aarav Infrastructure"], 1.2, 0.017, "mid"),
    ("BHARATGRID", "Bharat Gridworks Ltd (Demo)", "Power", ["Bharat Gridworks", "Gridworks"], 0.9, 0.013, "large"),
    ("CHAKRAPHARMA", "Chakra Pharmaceuticals Ltd (Demo)", "Pharma", ["Chakra Pharma", "Chakra Pharmaceuticals"], 0.7, 0.015, "mid"),
    ("DHRUVBANK", "Dhruv Bank Ltd (Demo)", "Banking", ["Dhruv Bank"], 1.1, 0.012, "large"),
    ("EKAMSOFT", "Ekam Software Services Ltd (Demo)", "IT Services", ["Ekam Software", "Ekam Soft"], 0.8, 0.014, "large"),
    ("GANGAFOODS", "Ganga Foods Ltd (Demo)", "FMCG", ["Ganga Foods"], 0.6, 0.011, "mid"),
    ("HIMALAYAAUTO", "Himalaya Autoworks Ltd (Demo)", "Automobile", ["Himalaya Auto", "Himalaya Autoworks"], 1.0, 0.016, "mid"),
    ("INDUSSTEEL", "Indus Steel Corporation Ltd (Demo)", "Metals", ["Indus Steel"], 1.4, 0.02, "large"),
    ("JALVAYU", "Jalvayu Renewables Ltd (Demo)", "Renewables", ["Jalvayu Renewables", "Jalvayu"], 1.3, 0.022, "small"),
    ("KAVERITEL", "Kaveri Telecom Ltd (Demo)", "Telecom", ["Kaveri Telecom"], 0.9, 0.015, "large"),
]
INDEX_TICKER = "DEMO50"
INDEX_NAME = "Demo 50 Composite Index (Synthetic)"

CREDIBLE_PUBLISHERS = ["Demo Financial Times of India", "Demo Market Wire", "Demo Business Standard Daily"]
LOW_QUALITY_PUBLISHERS = ["StockTipsGuru (Demo Blog)", "MultibaggerAlerts (Demo Forum)", "DalalBuzz (Demo Social)"]

BONUS_EVENT = ("HIMALAYAAUTO", date(2023, 6, 15), 2.0)  # 1:1 bonus -> 2 shares per old share


@dataclass
class DemoArticle:
    ticker: str
    title: str
    body: str
    publisher: str
    url: str
    published_at: datetime
    first_seen_at: datetime
    kind: str  # genuine | fabricated | exaggerated | syndicated | neutral
    polarity: int
    label: str  # credible | not_credible


@dataclass
class DemoEvidence:
    ticker: str
    doc_type: str
    authority: str
    title: str
    body: str
    url: str
    published_at: datetime
    first_seen_at: datetime


@dataclass
class DemoDataset:
    dates: list[date]
    prices: dict[str, pd.DataFrame]
    articles: list[DemoArticle] = field(default_factory=list)
    evidence: list[DemoEvidence] = field(default_factory=list)
    corporate_actions: list[dict] = field(default_factory=list)


def demo_calendar() -> list[date]:
    hol = {date.fromisoformat(h) for h in DEMO_HOLIDAYS}
    return [d.date() for d in pd.bdate_range(DEMO_START, DEMO_END) if d.date() not in hol]


def _ist(d: date, hh: int, mm: int) -> datetime:
    return datetime.combine(d, time(hh, mm), tzinfo=IST).astimezone(UTC)


_GENUINE_POS = [
    ("{name} bags {amt} order from {client}", "{name} said in an exchange filing that it has received a {amt} order from {client} for {project}. The order is to be executed over {months} months, the company told the exchange."),
    ("{name} Q{q} net profit rises {pct} to {amt}", "{name} reported a {pct} year-on-year increase in consolidated net profit to {amt} for Q{q}, according to its regulatory filing. Revenue grew on stronger demand, the company said in a statement."),
    ("{name} board approves dividend of Rs {div} per share", "The board of {name} approved an interim dividend of Rs {div} per share, the company said in an exchange filing on {d}."),
]
_GENUINE_NEG = [
    ("{name} Q{q} profit falls {pct} on margin pressure", "{name} reported a {pct} decline in net profit to {amt} for Q{q}, citing higher input costs, according to its regulatory filing."),
    ("{name} receives show cause notice from regulator", "{name} disclosed in an exchange filing that it received a show cause notice related to disclosure lapses. The company said it will respond within the stipulated time."),
]
_FAKE_POS = [
    ("BREAKING!!! {name} to win MASSIVE {amt} government contract - sure shot multibagger", "Sources say {name} is about to bag a huge {amt} defence contract. Insider tip from people familiar: stock could skyrocket 10x before it's too late! Don't miss this jackpot!!"),
    ("{name} secret merger talks leaked, shares could double", "According to sources, {name} is reportedly in secret merger talks. Chatter on Telegram groups suggests the stock may double. Act now, this is guaranteed!"),
    ("{name} set to receive {amt} order, says market buzz", "Market buzz suggests {name} might receive a {amt} order soon. Unnamed people familiar with the matter said the deal could be massive."),
]
_FAKE_NEG = [
    ("SHOCKING: {name} promoters under fraud probe, stock to crash", "Rumours on social media claim {name} promoters are under a secret fraud investigation. Sources say the stock could crash. Sell before it's too late!!"),
]
_CLIENTS = ["National Highways Authority (Demo)", "State Power Board (Demo)", "Metro Rail Corp (Demo)", "a large PSU (Demo)"]
_PROJECTS = ["an expressway package", "a transmission line project", "a metro civil works package", "a solar EPC project"]


def _fmt_amt(crore: float) -> str:
    return f"Rs {crore:,.0f} crore"


def generate_demo_dataset(seed: int = DEMO_SEED) -> DemoDataset:
    rng = np.random.default_rng(seed)
    dates = demo_calendar()
    n = len(dates)
    tickers = [c[0] for c in COMPANIES]

    # ---- market + regime
    regime_vol = np.where((np.arange(n) > 250) & (np.arange(n) < 380), 1.6, 1.0)
    market = rng.normal(0.00045, 0.0095, n) * regime_vol
    market[250:380] -= 0.0012  # synthetic drawdown period
    shocks = {t: np.zeros(n) for t in tickers}

    articles: list[DemoArticle] = []
    evidence: list[DemoEvidence] = []

    def next_idx(dt: datetime) -> int:
        """Index of the first trading day whose 15:30 IST cutoff is at/after dt (decision day)."""
        local = dt.astimezone(IST)
        for i, d in enumerate(dates):
            if d > local.date() or (d == local.date() and local.time() <= time(15, 30)):
                return i
        return n - 1

    # ---- events
    for ci, (tk, name, _sector, _aliases, _beta, _vol, _cap) in enumerate(COMPANIES):
        n_events = int(rng.integers(26, 36))
        days = sorted(rng.choice(np.arange(30, n - 10), size=n_events, replace=False))
        short = name.replace(" Ltd (Demo)", "").replace(" Corporation", "")
        for di in days:
            d = dates[int(di)]
            kind = rng.choice(["genuine", "fabricated", "exaggerated", "neutral"], p=[0.48, 0.24, 0.12, 0.16])
            hh, mm = int(rng.integers(8, 20)), int(rng.integers(0, 59))
            pub = _ist(d, hh, mm)
            seen = pub + timedelta(minutes=int(rng.integers(3, 90)))
            dec = next_idx(seen)
            amt = float(rng.choice([150, 320, 480, 750, 1200, 2100, 3400]))
            q = int(rng.integers(1, 5))
            pct = f"{int(rng.integers(6, 38))}%"
            fill = dict(name=short, amt=_fmt_amt(amt), client=rng.choice(_CLIENTS), project=rng.choice(_PROJECTS),
                        months=int(rng.integers(12, 36)), q=q, pct=pct, div=int(rng.integers(2, 15)), d=d.strftime("%d %b %Y"))
            if kind == "genuine":
                pos = rng.random() < 0.65
                title_t, body_t = (_GENUINE_POS if pos else _GENUINE_NEG)[int(rng.integers(0, 3 if pos else 2))]
                pol = 1 if pos else -1
                pubr = rng.choice(CREDIBLE_PUBLISHERS)
                title, body = title_t.format(**fill), body_t.format(**fill)
                ev_time = pub - timedelta(minutes=int(rng.integers(5, 120)))
                evidence.append(DemoEvidence(
                    tk, "announcement", "DEMO Exchange", f"{short}: Disclosure under Regulation 30 (Demo)",
                    f"{short} hereby informs the exchange: " + body.replace("according to its regulatory filing", "").replace("the company said in an exchange filing", "")
                    + f" Amount: {fill['amt']}.",
                    f"https://demo.finsight.local/announcements/{tk.lower()}/{d.isoformat()}-{ci}{di}", ev_time, ev_time + timedelta(minutes=2)))
                articles.append(DemoArticle(tk, title, body, pubr, f"https://demo.finsight.local/news/{tk.lower()}/{d.isoformat()}-{di}",
                                            pub, seen, "genuine", pol, "credible"))
                for k in range(1, 4):
                    if dec + k < n:
                        shocks[tk][dec + k] += pol * 0.006 * (1.2 - 0.3 * k)
                # syndication: same story reprinted
                if rng.random() < 0.35:
                    for r in range(int(rng.integers(1, 4))):
                        rp = CREDIBLE_PUBLISHERS[(CREDIBLE_PUBLISHERS.index(pubr) + r + 1) % len(CREDIBLE_PUBLISHERS)]
                        st = seen + timedelta(minutes=int(rng.integers(10, 240)))
                        articles.append(DemoArticle(tk, title, body + " (Syndicated copy.)", rp,
                                                    f"https://demo.finsight.local/news/{tk.lower()}/{d.isoformat()}-{di}-s{r}",
                                                    st - timedelta(minutes=5), st, "syndicated", pol, "credible"))
            elif kind == "fabricated":
                pos = rng.random() < 0.8
                title_t, body_t = (_FAKE_POS[int(rng.integers(0, 3))] if pos else _FAKE_NEG[0])
                pol = 1 if pos else -1
                title, body = title_t.format(**fill), body_t.format(**fill)
                articles.append(DemoArticle(tk, title, body, rng.choice(LOW_QUALITY_PUBLISHERS),
                                            f"https://demo.finsight.local/social/{tk.lower()}/{d.isoformat()}-{di}" if rng.random() < 0.5 else "",
                                            pub, seen, "fabricated", pol, "not_credible"))
                if dec + 1 < n:  # pump and revert
                    shocks[tk][dec + 1] += pol * 0.012
                    for k in range(2, 5):
                        if dec + k < n:
                            shocks[tk][dec + k] -= pol * 0.0055
                if rng.random() < 0.55:  # company clarification arrives ~1 day later
                    ct = seen + timedelta(hours=int(rng.integers(18, 40)))
                    evidence.append(DemoEvidence(
                        tk, "clarification", "DEMO Exchange", f"{short}: Clarification on news item (Demo)",
                        f"With reference to the news item regarding {short}, the company clarifies that it has not received any such order "
                        f"and is not aware of any such development. The reports are speculative and baseless. Claimed figure {fill['amt']} is incorrect.",
                        f"https://demo.finsight.local/announcements/{tk.lower()}/{d.isoformat()}-clar-{di}", ct, ct + timedelta(minutes=3)))
            elif kind == "exaggerated":
                true_amt = amt / 10
                fill_true = dict(fill, amt=_fmt_amt(true_amt))
                title = f"{short} wins mammoth {fill['amt']} order, stock may skyrocket"
                body = (f"{short} has reportedly bagged a {fill['amt']} order from {fill['client']}, people familiar said. "
                        f"Analysts on social media say the stock could double.")
                ev_time = pub - timedelta(hours=2)
                evidence.append(DemoEvidence(
                    tk, "announcement", "DEMO Exchange", f"{short}: Receipt of order (Demo)",
                    f"{short} informs that it has received an order worth {fill_true['amt']} from {fill['client']} for {fill['project']}.",
                    f"https://demo.finsight.local/announcements/{tk.lower()}/{d.isoformat()}-ord-{di}", ev_time, ev_time + timedelta(minutes=2)))
                articles.append(DemoArticle(tk, title, body, rng.choice(LOW_QUALITY_PUBLISHERS + CREDIBLE_PUBLISHERS[:1]),
                                            f"https://demo.finsight.local/news/{tk.lower()}/{d.isoformat()}-x{di}", pub, seen,
                                            "exaggerated", 1, "not_credible"))
                if dec + 1 < n:
                    shocks[tk][dec + 1] += 0.008
                    for k in range(2, 4):
                        if dec + k < n:
                            shocks[tk][dec + k] -= 0.0035
            else:
                title = f"{short} management to meet analysts next week"
                body = f"{short} said it will hold an analyst and investor meeting on {fill['d']}, according to an exchange filing."
                articles.append(DemoArticle(tk, title, body, rng.choice(CREDIBLE_PUBLISHERS),
                                            f"https://demo.finsight.local/news/{tk.lower()}/{d.isoformat()}-n{di}", pub, seen, "neutral", 0, "credible"))

    # ---- prices
    prices: dict[str, pd.DataFrame] = {}
    comp_closes = []
    for (tk, _name, _sector, _aliases, beta, vol, _cap), base in zip(COMPANIES, rng.uniform(150, 3200, len(COMPANIES)), strict=True):
        idio = rng.normal(0.0001, vol, n)
        r = beta * market + idio + shocks[tk]
        close = base * np.exp(np.cumsum(np.log1p(r)))
        gap = rng.normal(0, vol * 0.35, n)
        open_ = np.empty(n)
        open_[0] = base
        open_[1:] = close[:-1] * (1 + gap[1:] + 0.35 * (shocks[tk][1:]))
        hi = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, vol * 0.4, n)))
        lo = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, vol * 0.4, n)))
        volume = np.round(rng.lognormal(13, 0.4, n) * (1 + 4 * np.abs(shocks[tk])) / 10) * 10
        adj = close.copy()
        raw_close, raw_open, raw_hi, raw_lo = close.copy(), open_.copy(), hi.copy(), lo.copy()
        raw_vol = volume.copy()
        if tk == BONUS_EVENT[0]:
            ex_i = next(i for i, d in enumerate(dates) if d >= BONUS_EVENT[1])
            ratio = BONUS_EVENT[2]
            # adjusted series = continuous economics; raw (as-traded) series halves from ex-date
            raw_close[ex_i:] /= ratio
            raw_open[ex_i:] /= ratio
            raw_hi[ex_i:] /= ratio
            raw_lo[ex_i:] /= ratio
            raw_vol[ex_i:] *= ratio
            adj = close / ratio  # back-adjusted to post-bonus share basis
        prices[tk] = pd.DataFrame({
            "date": dates, "open": raw_open, "high": raw_hi, "low": raw_lo, "close": raw_close,
            "adj_close": adj, "volume": raw_vol,
        })
        comp_closes.append(close / close[0])
    idx_level = 10000 * np.mean(comp_closes, axis=0)
    idx_open = np.concatenate([[idx_level[0]], idx_level[:-1] * (1 + rng.normal(0, 0.002, n - 1))])
    prices[INDEX_TICKER] = pd.DataFrame({
        "date": dates, "open": idx_open, "high": np.maximum(idx_open, idx_level) * 1.003,
        "low": np.minimum(idx_open, idx_level) * 0.997, "close": idx_level, "adj_close": idx_level,
        "volume": np.zeros(n),
    })
    cas = [{"ticker": BONUS_EVENT[0], "ex_date": BONUS_EVENT[1].isoformat(), "action_type": "bonus", "ratio": BONUS_EVENT[2],
            "description": "1:1 bonus issue (synthetic)"}]
    articles.sort(key=lambda a: a.first_seen_at)
    return DemoDataset(dates, prices, articles, evidence, cas)


# ------------------------------------------------------------------ labelled synthetic news (training demo)
def generate_labeled_news(n: int = 1500, seed: int = 7, label_noise: float = 0.08) -> pd.DataFrame:
    """Synthetic labelled credibility dataset for exercising the training pipeline. NOT a research dataset."""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        tk, name, *_ = COMPANIES[int(rng.integers(0, len(COMPANIES)))]
        short = name.replace(" Ltd (Demo)", "")
        amt = _fmt_amt(float(rng.choice([90, 240, 510, 860, 1500, 2600])))
        credible = rng.random() < 0.55
        fill = dict(name=short, amt=amt, client=rng.choice(_CLIENTS), project=rng.choice(_PROJECTS),
                    months=int(rng.integers(6, 40)), q=int(rng.integers(1, 5)), pct=f"{int(rng.integers(3, 45))}%",
                    div=int(rng.integers(1, 20)), d="12 Mar 2024")
        if credible:
            pool = _GENUINE_POS + _GENUINE_NEG
            t, b = pool[int(rng.integers(0, len(pool)))]
            pub = rng.choice(CREDIBLE_PUBLISHERS + LOW_QUALITY_PUBLISHERS[:1], p=[0.3, 0.3, 0.3, 0.1])
            if rng.random() < 0.2:
                b += " Shares could surge further, analysts said."
        else:
            pool = _FAKE_POS + _FAKE_NEG
            t, b = pool[int(rng.integers(0, len(pool)))]
            pub = rng.choice(LOW_QUALITY_PUBLISHERS + CREDIBLE_PUBLISHERS[:1], p=[0.3, 0.3, 0.25, 0.15])
            if rng.random() < 0.3:
                b = b.replace("!!", ".").replace("BREAKING", "Update")
        label = int(credible)
        if rng.random() < label_noise:
            label = 1 - label
        rows.append({"title": t.format(**fill), "body": b.format(**fill), "publisher": pub, "ticker": tk,
                     "url": f"https://demo.finsight.local/train/{i}" if rng.random() < 0.7 else "", "label": label})
    return pd.DataFrame(rows)


def generate_dirty_ohlcv_sample(seed: int = 11) -> pd.DataFrame:
    """A small messy OHLCV CSV for the Data Quality Center demo (synthetic, with injected defects)."""
    ds = generate_demo_dataset()
    rng = np.random.default_rng(seed)
    frames = []
    for tk in ("AARAVINFRA", "DHRUVBANK", "HIMALAYAAUTO"):
        df = ds.prices[tk].iloc[560:700].copy()
        df.insert(0, "Symbol", tk + (".NS" if tk == "DHRUVBANK" else ""))
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    df = df.drop(columns=["adj_close"])
    df["date"] = [d.strftime("%d/%m/%Y") if i % 9 == 0 else d.isoformat() for i, d in enumerate(df["date"])]
    df = df.rename(columns={"date": "Date", "open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"})
    for c in ("Open", "High", "Low", "Close"):
        df[c] = df[c].round(2)
    df = df.astype({"Close": "object", "Volume": "object"})
    df.loc[25, "Close"] = float(df.loc[25, "Close"]) * 4.8  # bad tick
    df.loc[60, "High"] = float(df.loc[60, "Low"]) * 0.8  # impossible OHLC
    df.loc[[80, 81], "Close"] = ["N/A", None]
    df.loc[95, "Volume"] = -1200
    df.loc[150, "Close"] = -3.2
    df.loc[200, "Volume"] = None
    df = pd.concat([df, df.iloc[[10, 11]]], ignore_index=True)  # duplicates
    df = df.drop(index=[300, 301]).reset_index(drop=True)  # missing sessions
    extra = pd.DataFrame([{"Symbol": "BAD TICKER!", "Date": "2023-07-01", "Open": 1, "High": 1, "Low": 1, "Close": 1, "Volume": 1},
                          {"Symbol": "AARAVINFRA", "Date": "31/31/2023", "Open": 1, "High": 1, "Low": 1, "Close": 1, "Volume": 1}])
    df = pd.concat([df, extra], ignore_index=True)
    return df.sample(frac=1.0, random_state=int(rng.integers(0, 1000))).reset_index(drop=True)
