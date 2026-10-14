#!/usr/bin/env python
"""Import real daily market data into the (non-demo) market store.

Examples (from the repository root):
    python scripts/import_market_data.py --provider yfinance --tickers RELIANCE TCS INFY NIFTY50 --start 2019-01-01
    python scripts/import_market_data.py --provider yfinance --nifty50 --start 2018-01-01

Requires network access to the provider. Failures are reported per ticker; nothing is fabricated.
The Nifty 50 list is a static snapshot (survivorship bias) — see docs/DATA_SOURCES.md.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.db.session import session_scope  # noqa: E402
from app.main import run_migrations  # noqa: E402
from app.services.ingestion.service import run_market_import, sync_sources  # noqa: E402
from app.services.ingestion.universe import NIFTY50  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", default="yfinance", choices=["yfinance", "alpha_vantage"])
    ap.add_argument("--tickers", nargs="*", default=[])
    ap.add_argument("--nifty50", action="store_true", help="all constituents of the bundled snapshot + the index")
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--end", default=date.today().isoformat())
    a = ap.parse_args()
    tickers = [t.upper() for t in a.tickers]
    if a.nifty50:
        tickers = [t for t, _, _ in NIFTY50] + ["NIFTY50"]
    if not tickers:
        ap.error("give --tickers or --nifty50")
    run_migrations()
    with session_scope() as db:
        sync_sources(db)
        res = run_market_import(db, a.provider, tickers, date.fromisoformat(a.start), date.fromisoformat(a.end),
                                progress=lambda f, m: print(f"{f:5.0%} {m}"))
    print(f"Inserted {res['inserted']} bars.")
    for e in res["errors"]:
        print("ERROR", e)
    return 0 if res["inserted"] else 1


if __name__ == "__main__":
    sys.exit(main())
