"""Live market: exchange file parsers, universe merge, official EOD import, quote parsing, scalable entity linking,
LIMIT / stop-loss simulated orders and the market endpoints. No network: provider payloads are fixtures in the
exchanges' published formats."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import drain_jobs, register
from sqlalchemy import select

from app.db.session import session_scope
from app.models import ArticleTicker, LiveQuote, MarketPrice, NewsArticle, Symbol, User
from app.services.market_data import exchanges as ex
from app.services.market_data import quotes as qsvc
from app.services.market_data.session import IST, market_status
from app.services.market_data.sync import clean_name, import_bhavcopy, sync_universe

API = "/api/v1"

NSE_LIST = b"""SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE
RELIANCE,Reliance Industries Limited,EQ,29-NOV-1995,10,1,INE002A01018,10
TCS,Tata Consultancy Services Limited,EQ,25-AUG-2004,1,1,INE467B01029,1
ZZTESTCO,Zz Test Company Limited,BE,01-JAN-2020,10,1,INE999Z01011,10
ZZDEBT,Zz Debt Instrument,N1,01-JAN-2020,10,1,INE999Z07011,1000
"""

BSE_LIST = json.dumps([
    {"SCRIP_CD": "500325", "Scrip_Name": "Reliance Industries Ltd", "Status": "Active", "GROUP": "A ", "FACE_VALUE": "10.00",
     "ISIN_NUMBER": "INE002A01018", "INDUSTRY": "Refineries & Marketing", "scrip_id": "RELIANCE", "Segment": "Equity",
     "Issuer_Name": "Reliance Industries Ltd."},
    {"SCRIP_CD": "590001", "Scrip_Name": "ZZ BSE ONLY", "Status": "Active", "GROUP": "X ", "FACE_VALUE": "10.00",
     "ISIN_NUMBER": "INE999Z01029", "INDUSTRY": "Textiles", "scrip_id": "ZZBSEONLY", "Segment": "Equity",
     "Issuer_Name": "ZZ BSE ONLY TEXTILES LIMITED"},
    {"SCRIP_CD": "590002", "Scrip_Name": "ZZ SUSPENDED", "Status": "Suspended", "ISIN_NUMBER": "INE999Z01037",
     "scrip_id": "ZZSUSP", "Segment": "Equity", "Issuer_Name": "ZZ Suspended Ltd"},
]).encode()

UDIFF_HEADER = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,"
                "FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,"
                "TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4")


def udiff(src: str, d: str, rows: list[tuple]) -> bytes:
    lines = [UDIFF_HEADER]
    for fid, isin, tkr, series, o, h, lo, c, pc, vol in rows:
        lines.append(f"{d},{d},CM,{src},STK,{fid},{isin},{tkr},{series},,,,,{tkr} LTD,{o},{h},{lo},{c},{c},{pc},,,,,{vol},{vol * c},10,F1,1,,,,,")
    return ("\n".join(lines) + "\n").encode()


def make_admin(client) -> dict:  # noqa: ANN001
    u = register(client)
    with session_scope() as db:
        db.get(User, u["user"]["id"]).role = "admin"
    return u


# ------------------------------------------------------------------------------------------ parsers
def test_parse_nse_list_handles_official_headers():
    rows = ex.parse_nse_equity_list(NSE_LIST)
    assert [r.ticker for r in rows] == ["RELIANCE", "TCS", "ZZTESTCO", "ZZDEBT"]
    assert rows[0].isin == "INE002A01018" and rows[0].series == "EQ" and rows[0].listing_date == date(1995, 11, 29)


def test_parse_bse_list_json_and_csv_skip_inactive():
    rows = ex.parse_bse_scrip_list(BSE_LIST)
    assert [r.bse_code for r in rows] == ["500325", "590001"]
    assert rows[0].industry == "Refineries & Marketing"
    csv_rows = ex.parse_bse_scrip_list(b"Security Code,Security Id,Security Name,Status,ISIN No,Industry\n500325,RELIANCE,"
                                       b"RELIANCE INDUSTRIES LTD.,Active,INE002A01018,Refineries\n")
    assert csv_rows[0].isin == "INE002A01018" and csv_rows[0].ticker == "RELIANCE"


def test_parse_bhavcopy_udiff_zip_and_legacy():
    raw = udiff("NSE", "2026-10-13", [(2885, "INE002A01018", "RELIANCE", "EQ", 1400, 1420, 1395, 1415.5, 1398, 5_000_000),
                                      (1, "INE999Z07011", "ZZDEBT", "N1", 1000, 1000, 1000, 1000, 1000, 10)])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("BhavCopy_NSE_CM_0_0_0_20261013_F_0000.csv", raw)
    rows = ex.parse_bhavcopy(buf.getvalue(), "NSE")
    assert len(rows) == 1 and rows[0].ticker == "RELIANCE" and rows[0].close == 1415.5 and rows[0].trade_date == date(2026, 10, 13)
    legacy = ex.parse_bhavcopy(b"SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,TOTALTRADES,ISIN\n"
                               b"TCS,EQ,4000,4050,3990,4040,4041,3995,100000,404000000,13-OCT-2026,5000,INE467B01029\n", "NSE")
    assert legacy[0].prev_close == 3995 and legacy[0].isin == "INE467B01029"


def test_clean_name():
    assert clean_name("Reliance Industries Limited") == "Reliance Industries"
    assert clean_name("ZZ BSE ONLY TEXTILES LIMITED") == "Zz BSE Only Textiles"
    assert clean_name("DR. REDDY'S LABORATORIES LTD.") == "Dr. Reddy's Laboratories"
    assert clean_name("HDFC BANK LTD.") == "HDFC Bank"


# ------------------------------------------------------------------------------------------ universe + EOD
@pytest.fixture(scope="module")
def universe(app):  # noqa: ARG001 - ensures migrations ran
    with session_scope() as db:
        res = sync_universe(db, ex.parse_nse_equity_list(NSE_LIST), ex.parse_bse_scrip_list(BSE_LIST))
    return res


def test_universe_merges_exchanges_by_isin(universe):
    assert universe["created"] >= 3
    with session_scope() as db:
        rel = db.scalar(select(Symbol).where(Symbol.isin == "INE002A01018"))
        assert rel.exchange == "NSE" and rel.ticker == "RELIANCE" and rel.bse_code == "500325"
        assert rel.listed_on == ["BSE", "NSE"] and rel.provider_symbol == "RELIANCE.NS" and rel.sector == "Refineries & Marketing"
        bse_only = db.scalar(select(Symbol).where(Symbol.isin == "INE999Z01029"))
        assert bse_only.exchange == "BSE" and bse_only.provider_symbol == "590001.BO" and bse_only.listed_on == ["BSE"]
        assert db.scalar(select(Symbol).where(Symbol.ticker == "ZZDEBT")) is None  # non-equity series skipped
        assert db.scalar(select(Symbol).where(Symbol.ticker == "ZZSUSP")) is None
        assert db.scalar(select(Symbol).where(Symbol.ticker == "SENSEX", Symbol.asset_type == "index")) is not None


def test_eod_import_stores_closes_and_quotes(universe):
    d = "2026-10-13"
    nse = ex.parse_bhavcopy(udiff("NSE", d, [(2885, "INE002A01018", "RELIANCE", "EQ", 1400, 1420, 1395, 1415.5, 1398, 5_000_000),
                                            (11536, "INE467B01029", "TCS", "EQ", 4000, 4050, 3990, 3960, 4000, 900_000)]), "NSE")
    bse = ex.parse_bhavcopy(udiff("BSE", d, [(500325, "INE002A01018", "RELIANCE", "A", 1401, 1419, 1396, 1414, 1397, 300_000),
                                            (590001, "INE999Z01029", "ZZBSEONLY", "X", 20, 22, 19, 21, 20, 50_000),
                                            (599999, "INE000X99999", "UNKNOWN", "X", 1, 1, 1, 1, 1, 1)]), "BSE")
    with session_scope() as db:
        r1 = import_bhavcopy(db, nse)
        r2 = import_bhavcopy(db, bse)
        assert r1["inserted"] == 2 and r2["inserted"] == 1 and r2["unmatched"] == 1  # BSE row for RELIANCE skipped (NSE wins)
        rel = db.scalar(select(Symbol).where(Symbol.ticker == "RELIANCE", Symbol.exchange == "NSE"))
        bars = db.scalars(select(MarketPrice).where(MarketPrice.symbol_id == rel.id)).all()
        assert len(bars) == 1 and bars[0].close == 1415.5 and bars[0].provider == "nse_bhavcopy"
        lq = db.scalar(select(LiveQuote).where(LiveQuote.symbol_id == rel.id))
        assert lq.kind == "eod" and lq.price == 1415.5 and lq.change_pct == pytest.approx(1415.5 / 1398 - 1)
        # re-import is idempotent
        assert import_bhavcopy(db, nse)["inserted"] == 0


# ------------------------------------------------------------------------------------------ quotes
CHART = {"meta": {"symbol": "RELIANCE.NS", "currency": "INR", "regularMarketPrice": 1422.1, "chartPreviousClose": 1415.5,
                  "regularMarketTime": 1792050000, "regularMarketDayHigh": 1430, "regularMarketDayLow": 1410,
                  "regularMarketVolume": 2_000_000, "fiftyTwoWeekHigh": 1600, "fiftyTwoWeekLow": 1100},
         "timestamp": [1792040000, 1792040300, 1792040600],
         "indicators": {"quote": [{"open": [1416, 1418, None], "high": [1419, 1421, None], "low": [1414, 1417, None],
                                   "close": [1418, 1420, None], "volume": [1000, 2000, None]}]}}


def test_parse_chart_quote_and_series():
    q = qsvc.parse_quote(CHART)
    assert q.price == 1422.1 and q.prev_close == 1415.5 and q.open == 1416 and q.as_of.tzinfo is not None
    bars = qsvc.parse_series(CHART)
    assert len(bars) == 2 and bars[-1]["close"] == 1420  # null bar dropped, never filled in
    with pytest.raises(qsvc.ProviderError):
        qsvc.parse_quote({"meta": {"symbol": "X"}})


def test_refresh_quotes_stores_delayed_quote(universe, monkeypatch):
    monkeypatch.setattr(qsvc, "fetch_chart", lambda sym, *a, **k: CHART)
    with session_scope() as db:
        rel = db.scalar(select(Symbol).where(Symbol.ticker == "RELIANCE", Symbol.exchange == "NSE"))
        res = qsvc.refresh_quotes(db, [rel], market_open=True, force=True)
        assert res["fetched"] == 1
        lq = db.scalar(select(LiveQuote).where(LiveQuote.symbol_id == rel.id))
        assert lq.kind == "delayed" and lq.price == 1422.1 and lq.source == "yahoo_chart"
        out = qsvc.quote_out(rel, lq)
        assert "unofficial" in out["freshness"] and out["available"]


# ------------------------------------------------------------------------------------------ linking
def test_linker_scales_and_respects_ticker_case():
    from app.services.credibility.pipeline import link_entities

    syms = [Symbol(id=10_000 + i, ticker=f"CO{i:04d}", exchange="NSE", name=f"Company Number {i:04d} Industries", asset_type="equity",
                   is_demo=False, aliases=[]) for i in range(5000)]
    syms.append(Symbol(id=99_001, ticker="IDEA", exchange="NSE", name="Vodafone Idea", asset_type="equity", is_demo=False, aliases=[]))
    syms.append(Symbol(id=99_002, ticker="INFY", exchange="NSE", name="Infosys", asset_type="equity", is_demo=False, aliases=[]))
    art = NewsArticle(title="Company Number 0042 Industries rallies; INFY flat", body="A great idea for infy investors and IDEA traders.",
                      is_demo=False)
    import time

    t0 = time.perf_counter()
    links = {s.ticker: rel for s, rel in link_entities(None, art, syms)}  # type: ignore[arg-type]
    assert time.perf_counter() - t0 < 2.0
    assert set(links) == {"CO0042", "INFY"}  # 'IDEA' is a stop-word ticker; lower-case 'infy' is not a ticker match
    assert links["CO0042"] >= 0.6


# ------------------------------------------------------------------------------------------ orders
def _quote(db, sym: Symbol, price: float, minutes_ago: int = 0) -> None:  # noqa: ANN001
    lq = db.scalar(select(LiveQuote).where(LiveQuote.symbol_id == sym.id))
    at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    if lq is None:
        lq = LiveQuote(symbol_id=sym.id, price=price, as_of=at, retrieved_at=at, source="test", kind="delayed")
        db.add(lq)
    lq.price, lq.as_of, lq.retrieved_at, lq.kind, lq.prev_close = price, at, at, "delayed", price
    db.flush()


def test_limit_and_stop_loss_orders(client, universe):
    h = register(client)["headers"]
    with session_scope() as db:
        tcs = db.scalar(select(Symbol).where(Symbol.ticker == "TCS", Symbol.exchange == "NSE"))
        _quote(db, tcs, 4000.0, minutes_ago=1)
        tid = tcs.id
    pid = client.post(f"{API}/portfolios", headers=h, json={"name": "Live", "initial_capital": 1_000_000, "data_mode": "real",
                                                           "max_position_weight": 1}).json()["id"]
    lim = client.post(f"{API}/portfolios/{pid}/orders", headers=h,
                      json={"symbol_id": tid, "side": "BUY", "quantity": 10, "order_type": "LIMIT", "limit_price": 3900}).json()
    assert lim["status"] == "open" and lim["order_type"] == "LIMIT" and lim["trade"] is None
    assert client.post(f"{API}/portfolios/{pid}/orders", headers=h,
                       json={"symbol_id": tid, "side": "BUY", "quantity": 1, "order_type": "LIMIT"}).json()["status"] == "rejected"
    # a newer quote at/below the limit fills it, never above the limit
    with session_scope() as db:
        _quote(db, db.get(Symbol, tid), 3890.0)
    orders = client.get(f"{API}/portfolios/{pid}/orders", headers=h).json()["items"]
    filled = next(o for o in orders if o["id"] == lim["id"])
    assert filled["status"] == "filled" and filled["trade"]["price"] <= 3900 and "LIMIT" in filled["trade"]["price_basis"]
    # stop-loss sell rests until the price falls through the trigger
    sl = client.post(f"{API}/portfolios/{pid}/orders", headers=h,
                     json={"symbol_id": tid, "side": "SELL", "quantity": 10, "order_type": "SL", "trigger_price": 3800}).json()
    assert sl["status"] == "open"
    with session_scope() as db:
        _quote(db, db.get(Symbol, tid), 3850.0)
    assert client.get(f"{API}/portfolios/{pid}/orders", headers=h, params={"status": "open"}).json()["total"] == 1
    with session_scope() as db:
        _quote(db, db.get(Symbol, tid), 3790.0)
    v = client.get(f"{API}/portfolios/{pid}", headers=h).json()["valuation"]
    assert v["holdings"] == []
    # cancel
    o = client.post(f"{API}/portfolios/{pid}/orders", headers=h,
                    json={"symbol_id": tid, "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": 100}).json()
    c = client.post(f"{API}/portfolios/{pid}/orders/{o['id']}/cancel", headers=h).json()
    assert c["status"] == "cancelled"
    assert client.post(f"{API}/portfolios/{pid}/orders/{o['id']}/cancel", headers=h).status_code == 422


# ------------------------------------------------------------------------------------------ endpoints
def test_market_endpoints(client, universe):
    h = register(client)["headers"]
    st = client.get(f"{API}/market/status", headers=h).json()
    assert st["state"] in ("open", "pre_open", "closed", "holiday") and st["universe"]["equities"] >= 3
    scr = client.get(f"{API}/market/screener", headers=h, params={"q": "reliance"}).json()
    assert scr["total"] == 1 and scr["items"][0]["quote"]["available"]
    by_change = client.get(f"{API}/market/screener", headers=h, params={"sort": "change_pct", "direction": "desc", "page_size": 200}).json()
    changes = [r["quote"]["change_pct"] for r in by_change["items"] if r["quote"].get("change_pct") is not None]
    assert changes == sorted(changes, reverse=True)
    assert client.get(f"{API}/market/screener", headers=h, params={"exchange": "BSE"}).json()["total"] >= 2
    idx = client.get(f"{API}/market/indices", headers=h, params={"group": "headline"}).json()["items"]
    assert idx[0]["ticker"] == "NIFTY50" and any(i["ticker"] == "SENSEX" for i in idx)
    secs = client.get(f"{API}/market/sectors", headers=h).json()
    assert secs["breadth"] is None or secs["breadth"]["total"] >= 1
    mv = client.get(f"{API}/market/movers", headers=h, params={"kind": "active", "min_price": 0}).json()
    assert isinstance(mv["items"], list)
    sid = scr["items"][0]["id"]
    news = client.get(f"{API}/market/symbols/{sid}/news", headers=h).json()
    assert news["refreshing"] is False and news["items"] == []  # live fetching disabled in tests
    intr = client.get(f"{API}/market/intraday", headers=h, params={"symbol_id": sid}).json()
    assert intr["available"] is False and "disabled" in intr["reason"]
    assert client.post(f"{API}/market/universe/sync", headers=h).status_code == 403


def test_admin_uploads(client, universe):
    admin = make_admin(client)["headers"]
    r = client.post(f"{API}/market/universe/upload", headers=admin, data={"kind": "nse"},
                    files={"file": ("EQUITY_L.csv", NSE_LIST, "text/csv")})
    assert r.status_code == 200 and r.json()["rows"] == 4
    bad = client.post(f"{API}/market/eod/upload", headers=admin, data={"exchange": "NSE"}, files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")})
    assert bad.status_code == 422
    ok = client.post(f"{API}/market/eod/upload", headers=admin, data={"exchange": "NSE"},
                     files={"file": ("b.csv", udiff("NSE", "2026-10-12", [(11536, "INE467B01029", "TCS", "EQ", 1, 2, 1, 2, 1, 1)]), "text/csv")})
    assert ok.status_code == 200 and ok.json()["inserted"] == 1


def test_company_news_job_links_by_query(client, universe, monkeypatch):
    from app.services.market_data import news as nsvc

    feed = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
    <item><title>Reliance Industries shares rise after results - Example Daily</title><link>https://news.example/1</link>
    <pubDate>Mon, 13 Oct 2026 10:00:00 GMT</pubDate><description>Reliance Industries shares rise after results Example Daily</description>
    <source url="https://example.com">Example Daily</source></item>
    <item><title>Oil-to-telecom major posts record profit - Other Wire</title><link>https://news.example/2</link>
    <pubDate>Mon, 13 Oct 2026 11:00:00 GMT</pubDate><source url="https://other.example">Other Wire</source></item>
    </channel></rss>"""
    items = nsvc.parse_feed(feed)
    assert items[0]["title"] == "Reliance Industries shares rise after results" and items[0]["publisher"] == "Example Daily"
    with session_scope() as db:
        rel = db.scalar(select(Symbol).where(Symbol.ticker == "RELIANCE", Symbol.exchange == "NSE"))
        assert nsvc.store_items(db, rel, items) == 2
        links = db.scalars(select(ArticleTicker).where(ArticleTicker.symbol_id == rel.id)).all()
        assert len(links) == 2 and all(lk.method == "query" for lk in links)  # explicit link survives reprocessing
    h = register(client)["headers"]
    news = client.get(f"{API}/market/symbols/{rel.id}/news", headers=h).json()["items"]
    assert len(news) == 2 and news[0]["publisher"] in ("Other Wire", "Example Daily") and news[0]["sentiment"] is not None
    drain_jobs()


def test_market_session_clock():
    sat = datetime(2026, 10, 17, 11, 0, tzinfo=IST)
    assert market_status(None, sat)["state"] == "closed"
    mon_open = datetime(2026, 10, 19, 10, 0, tzinfo=IST)
    st = market_status(None, mon_open)
    assert st["state"] == "open" and st["is_open"]
    assert market_status(None, datetime(2026, 10, 19, 9, 5, tzinfo=IST))["state"] == "pre_open"
    assert market_status(None, datetime(2026, 10, 19, 15, 31, tzinfo=IST))["next_open"].startswith("2026-10-20T09:15")


def test_price_alert_uses_intraday_quote_once_per_session(universe):
    from app.models import AlertRule
    from app.services.alerts import evaluate_rule

    with session_scope() as db:
        u = User(email="alert-live@finsight.example", password_hash="x", role="analyst")
        db.add(u)
        db.flush()
        tcs = db.scalar(select(Symbol).where(Symbol.ticker == "TCS", Symbol.exchange == "NSE"))
        _quote(db, tcs, 4200.0)
        rule = AlertRule(user_id=u.id, name="TCS above 4100", alert_type="price_above", symbol_id=tcs.id, threshold=4100,
                         channels=["in_app"], enabled=True, cooldown_minutes=0, state={})
        db.add(rule)
        db.flush()
        ev = evaluate_rule(db, rule)
        assert ev is not None and "traded at" in ev.message and "4,200.00" in ev.message
        assert evaluate_rule(db, rule) is None  # same session: no repeat


def test_provider_metadata_fits_data_source_columns():
    """PostgreSQL enforces VARCHAR lengths (SQLite does not): registry text must fit the data_sources columns."""
    from app.models import DataSource
    from app.services.ingestion.service import provider_registry

    cols = DataSource.__table__.c
    for key, p in provider_registry().items():
        i = p.info
        for field, value in (("key", i.key), ("name", i.name), ("category", i.category), ("description", i.description),
                             ("cadence", i.cadence), ("terms_note", i.terms_note), ("rate_limit_info", i.rate_limit_info)):
            limit = cols[field].type.length
            assert len(value) <= limit, f"{key}.{field} is {len(value)} chars (column allows {limit})"
