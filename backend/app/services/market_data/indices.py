"""Indian market indices tracked by the platform.

Each entry: (ticker, exchange, display name, quote-provider symbol, news query, group).
Quote symbols are Yahoo Finance identifiers. If a provider stops serving one, the UI shows it as unavailable;
values are never substituted. Override or extend this list via ``configs/indices.yaml`` (same fields).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import yaml

from app.core.config import get_settings


@dataclass(frozen=True)
class IndexDef:
    ticker: str
    exchange: str
    name: str
    provider_symbol: str
    news_query: str
    group: str  # broad | sectoral | volatility


_DEFAULT = [
    IndexDef("NIFTY50", "NSE", "NIFTY 50", "^NSEI", "Nifty 50", "broad"),
    IndexDef("SENSEX", "BSE", "BSE SENSEX", "^BSESN", "Sensex", "broad"),
    IndexDef("BANKNIFTY", "NSE", "NIFTY BANK", "^NSEBANK", "Bank Nifty", "broad"),
    IndexDef("FINNIFTY", "NSE", "NIFTY FINANCIAL SERVICES", "NIFTY_FIN_SERVICE.NS", "Nifty Financial Services", "sectoral"),
    IndexDef("NIFTYNEXT50", "NSE", "NIFTY NEXT 50", "^NSMIDCP", "Nifty Next 50", "broad"),
    IndexDef("NIFTY100", "NSE", "NIFTY 100", "^CNX100", "Nifty 100 index", "broad"),
    IndexDef("NIFTY500", "NSE", "NIFTY 500", "^CRSLDX", "Nifty 500 index", "broad"),
    IndexDef("NIFTYMIDCAP50", "NSE", "NIFTY MIDCAP 50", "^NSEMDCP50", "Nifty Midcap", "broad"),
    IndexDef("INDIAVIX", "NSE", "INDIA VIX", "^INDIAVIX", "India VIX", "volatility"),
    IndexDef("NIFTYIT", "NSE", "NIFTY IT", "^CNXIT", "Nifty IT", "sectoral"),
    IndexDef("NIFTYAUTO", "NSE", "NIFTY AUTO", "^CNXAUTO", "Nifty Auto", "sectoral"),
    IndexDef("NIFTYPHARMA", "NSE", "NIFTY PHARMA", "^CNXPHARMA", "Nifty Pharma", "sectoral"),
    IndexDef("NIFTYFMCG", "NSE", "NIFTY FMCG", "^CNXFMCG", "Nifty FMCG", "sectoral"),
    IndexDef("NIFTYMETAL", "NSE", "NIFTY METAL", "^CNXMETAL", "Nifty Metal", "sectoral"),
    IndexDef("NIFTYREALTY", "NSE", "NIFTY REALTY", "^CNXREALTY", "Nifty Realty", "sectoral"),
    IndexDef("NIFTYENERGY", "NSE", "NIFTY ENERGY", "^CNXENERGY", "Nifty Energy", "sectoral"),
    IndexDef("NIFTYPSUBANK", "NSE", "NIFTY PSU BANK", "^CNXPSUBANK", "Nifty PSU Bank", "sectoral"),
    IndexDef("NIFTYMEDIA", "NSE", "NIFTY MEDIA", "^CNXMEDIA", "Nifty Media", "sectoral"),
    IndexDef("NIFTYINFRA", "NSE", "NIFTY INFRASTRUCTURE", "^CNXINFRA", "Nifty Infra", "sectoral"),
]


@lru_cache
def index_catalogue() -> list[IndexDef]:
    path = get_settings().configs_dir / "indices.yaml"
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        items = data.get("indices") or []
        if items:
            return [IndexDef(**{k: str(v) for k, v in it.items()}) for it in items]
    return list(_DEFAULT)


# Headline indices shown in the ticker strip, in display order
HEADLINE = ["NIFTY50", "SENSEX", "BANKNIFTY", "FINNIFTY", "NIFTYMIDCAP50", "INDIAVIX", "NIFTYIT"]
