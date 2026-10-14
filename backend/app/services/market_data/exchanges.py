"""Official NSE / BSE files: listed-securities masters and daily bhavcopies (end-of-day prices for every stock).

Sources (published by the exchanges for public download):
  * NSE equity master   EQUITY_L.csv   https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv
  * NSE SME master      SME_EQUITY_L.csv
  * BSE scrip master    JSON from https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w (active equities)
  * NSE CM bhavcopy     UDiFF  BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv.zip
  * BSE CM bhavcopy     UDiFF  BhavCopy_BSE_CM_0_0_0_YYYYMMDD_F_0000.CSV

Exchanges block some cloud IP ranges. Every file can therefore also be uploaded by an administrator
(``POST /market/universe/upload`` and ``POST /market/eod/upload``) and goes through the same parsers.
Parsers are tolerant of header spacing/case and never invent values: unparsable numbers become ``None``.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.services.ingestion.http import ProviderError, http_get

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/126.0 Safari/537.36")

NSE_EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_SME_URL = "https://nsearchives.nseindia.com/content/equities/SME_EQUITY_L.csv"
BSE_SCRIPS_URL = "https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w"
NSE_BHAV_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d}_F_0000.csv.zip"
BSE_BHAV_URL = "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{d}_F_0000.CSV"

# NSE series that represent ordinary equity trading (EQ rolling, BE/BZ trade-for-trade, SM/ST SME platform)
NSE_EQUITY_SERIES = {"EQ", "BE", "BZ", "SM", "ST", "SZ"}


@dataclass
class ListedCompany:
    exchange: str  # NSE | BSE
    ticker: str  # NSE symbol, or BSE scrip id (alphanumeric short name)
    name: str
    isin: str | None
    series: str = ""
    bse_code: str | None = None
    industry: str = ""
    listing_date: date | None = None
    face_value: float | None = None


@dataclass
class EodRow:
    exchange: str
    trade_date: date
    ticker: str  # NSE symbol or BSE scrip code
    isin: str | None
    series: str
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    prev_close: float | None
    volume: float | None
    value: float | None
    name: str = ""


def _num(v: Any) -> float | None:
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if not s or s in {"-", "NA", "N/A", "null", "None"}:
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if x == x else None


def _norm_row(row: dict[str, Any]) -> dict[str, str]:
    return {str(k).strip().upper().replace(" ", "_"): ("" if v is None else str(v).strip()) for k, v in row.items() if k is not None}


def _isin(v: str | None) -> str | None:
    v = (v or "").strip().upper()
    return v if len(v) == 12 and v[:2].isalpha() else None


def _decode(content: bytes) -> str:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _parse_date(v: str) -> date | None:
    v = (v or "").strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


# ----------------------------------------------------------------------------------------- masters
def parse_nse_equity_list(content: bytes) -> list[ListedCompany]:
    """EQUITY_L.csv / SME_EQUITY_L.csv: SYMBOL, NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT,
    ISIN NUMBER, FACE VALUE (headers carry stray spaces in the official file)."""
    out: list[ListedCompany] = []
    for raw in csv.DictReader(io.StringIO(_decode(content))):
        r = _norm_row(raw)
        sym = r.get("SYMBOL", "").upper()
        name = r.get("NAME_OF_COMPANY") or r.get("COMPANY_NAME") or ""
        if not sym or not name:
            continue
        out.append(ListedCompany("NSE", sym, name, _isin(r.get("ISIN_NUMBER") or r.get("ISIN")), r.get("SERIES", "").upper(),
                                 listing_date=_parse_date(r.get("DATE_OF_LISTING", "")), face_value=_num(r.get("FACE_VALUE"))))
    if not out:
        raise ProviderError("NSE equity list contained no recognisable rows (expected SYMBOL / NAME OF COMPANY columns)")
    return out


def parse_bse_scrip_list(content: bytes) -> list[ListedCompany]:
    """BSE scrip master. Accepts the JSON returned by the BSE API or the CSV downloadable from bseindia.com
    (columns such as Security Code, Security Id, Security Name / Issuer Name, Status, ISIN No, Industry)."""
    text = _decode(content).strip()
    rows: list[dict[str, str]]
    if text.startswith("[") or text.startswith("{"):
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("Table") or data.get("data") or []
        rows = [_norm_row(r) for r in data if isinstance(r, dict)]
    else:
        rows = [_norm_row(r) for r in csv.DictReader(io.StringIO(text))]
    out: list[ListedCompany] = []
    for r in rows:
        code = r.get("SCRIP_CD") or r.get("SECURITY_CODE") or r.get("SCRIP_CODE") or ""
        sid = (r.get("SCRIP_ID") or r.get("SECURITY_ID") or "").upper()
        name = r.get("ISSUER_NAME") or r.get("SCRIP_NAME") or r.get("SECURITY_NAME") or r.get("SCRIPNAME") or ""
        status = (r.get("STATUS") or "Active").lower()
        segment = (r.get("SEGMENT") or "Equity").lower()
        if not code or not name or status not in ("active", "") or "equity" not in segment:
            continue
        code = code.split(".")[0]
        out.append(ListedCompany("BSE", sid or code, name, _isin(r.get("ISIN_NUMBER") or r.get("ISIN_NO") or r.get("ISIN")),
                                 (r.get("GROUP") or "").upper(), bse_code=code, industry=r.get("INDUSTRY", ""),
                                 face_value=_num(r.get("FACE_VALUE"))))
    if not out:
        raise ProviderError("BSE scrip list contained no active equity rows")
    return out


def fetch_nse_equity_list(include_sme: bool = True) -> list[ListedCompany]:
    headers = {"User-Agent": BROWSER_UA, "Accept": "text/csv,*/*", "Referer": "https://www.nseindia.com/"}
    rows = parse_nse_equity_list(http_get(NSE_EQUITY_URL, headers=headers).content)
    if include_sme:
        with contextlib.suppress(ProviderError):  # SME list is optional; the main board list is what matters
            rows += parse_nse_equity_list(http_get(NSE_SME_URL, headers=headers, retries=1).content)
    return rows


def fetch_bse_scrip_list() -> list[ListedCompany]:
    headers = {"User-Agent": BROWSER_UA, "Accept": "application/json, text/plain, */*",
               "Referer": "https://www.bseindia.com/", "Origin": "https://www.bseindia.com"}
    resp = http_get(BSE_SCRIPS_URL, params={"Group": "", "Scripcode": "", "industry": "", "segment": "Equity", "status": "Active"},
                    headers=headers)
    return parse_bse_scrip_list(resp.content)


# ----------------------------------------------------------------------------------------- bhavcopy
def _unzip_if_needed(content: bytes) -> bytes:
    if content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if not names:
                raise ProviderError("bhavcopy archive contains no CSV")
            return z.read(names[0])
    return content


def parse_bhavcopy(content: bytes, exchange: str) -> list[EodRow]:
    """Parse an NSE or BSE cash-market bhavcopy. Supports the UDiFF format (TradDt, TckrSymb, ISIN, OpnPric, ...)
    used by both exchanges since July 2024 and the legacy NSE format (SYMBOL, SERIES, OPEN, ..., TIMESTAMP)."""
    text = _decode(_unzip_if_needed(content))
    out: list[EodRow] = []
    for raw in csv.DictReader(io.StringIO(text)):
        r = _norm_row(raw)
        if "TCKRSYMB" in r:  # UDiFF
            if r.get("FININSTRMTP", "STK").upper() not in ("STK", ""):
                continue
            series = r.get("SCTYSRS", "").upper()
            if exchange == "NSE" and series and series not in NSE_EQUITY_SERIES:
                continue
            d = _parse_date(r.get("TRADDT", "")) or _parse_date(r.get("BIZDT", ""))
            ticker = r.get("TCKRSYMB", "").upper() if exchange == "NSE" else (r.get("FININSTRMID") or r.get("TCKRSYMB", "")).upper()
            row = EodRow(exchange, d, ticker, _isin(r.get("ISIN")), series, _num(r.get("OPNPRIC")), _num(r.get("HGHPRIC")),
                         _num(r.get("LWPRIC")), _num(r.get("CLSPRIC")), _num(r.get("PRVSCLSGPRIC")), _num(r.get("TTLTRADGVOL")),
                         _num(r.get("TTLTRFVAL")), r.get("FININSTRMNM", ""))
        elif "SYMBOL" in r and "CLOSE" in r:  # legacy NSE cm bhavcopy
            series = r.get("SERIES", "").upper()
            if series not in NSE_EQUITY_SERIES:
                continue
            row = EodRow(exchange, _parse_date(r.get("TIMESTAMP", "")), r["SYMBOL"].upper(), _isin(r.get("ISIN")), series,
                         _num(r.get("OPEN")), _num(r.get("HIGH")), _num(r.get("LOW")), _num(r.get("CLOSE")), _num(r.get("PREVCLOSE")),
                         _num(r.get("TOTTRDQTY")), _num(r.get("TOTTRDVAL")))
        else:
            continue
        if row.trade_date is None or not row.ticker or row.close is None or row.close <= 0:
            continue
        out.append(row)
    if not out:
        raise ProviderError(f"{exchange} bhavcopy contained no equity rows (unrecognised format?)")
    return out


def fetch_bhavcopy(exchange: str, d: date) -> list[EodRow]:
    ds = d.strftime("%Y%m%d")
    if exchange == "NSE":
        url, headers = NSE_BHAV_URL.format(d=ds), {"User-Agent": BROWSER_UA, "Referer": "https://www.nseindia.com/"}
    elif exchange == "BSE":
        url, headers = BSE_BHAV_URL.format(d=ds), {"User-Agent": BROWSER_UA, "Referer": "https://www.bseindia.com/"}
    else:
        raise ValueError(exchange)
    try:
        resp = http_get(url, headers=headers, retries=1)
    except ProviderError as e:
        if e.status == 404:
            raise ProviderError(f"{exchange} bhavcopy for {d.isoformat()} is not published (holiday, weekend, or not yet released)",
                                status=404) from e
        raise
    return parse_bhavcopy(resp.content, exchange)
