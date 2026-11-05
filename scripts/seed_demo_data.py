#!/usr/bin/env python
"""Seed the clearly-labelled DEMO environment.

Usage (from the repository root):
    python scripts/seed_demo_data.py [--skip-model] [--activate-demo-model] [--force] [--public]

Creates: migrations, synthetic market/news/evidence data, research dataset registry, sample datasets,
an evaluated (not activated) credibility model trained on SYNTHETIC labels, and two development-only demo
accounts. Refuses to run in APP_ENV=production unless --force is given.

--public prepares a public demo deployment (allowed in production): it creates only the shared demo account,
with the least-privileged "user" role, and no support/admin account. Safe to run on every start (idempotent).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.base import utcnow  # noqa: E402
from app.db.session import session_scope  # noqa: E402
from app.main import run_migrations  # noqa: E402
from app.models import (  # noqa: E402
    AlertRule,
    Dataset,
    DatasetRegistryEntry,
    Experiment,
    ModelVersion,
    Portfolio,
    Symbol,
    TrainingRun,
    User,
    UserPreferences,
    Watchlist,
    WatchlistItem,
)
from app.schemas.common import Preferences  # noqa: E402
from app.security.passwords import hash_password  # noqa: E402
from app.services.cleaning.service import store_upload  # noqa: E402
from app.services.ingestion import demo as demo_mod  # noqa: E402
from app.services.ingestion.service import load_demo_dataset, sync_sources  # noqa: E402
from app.services.portfolio import paper  # noqa: E402

DEMO_USERS = [
    ("demo@finsight.example", "DemoPass123!", "Demo Analyst", "analyst"),
    ("support@finsight.example", "SupportPass123!", "Demo Support Agent", "admin"),
]

REGISTRY = [
    dict(key="demo_synthetic_market", name="FinSight synthetic demo market (fictional DEMO exchange)", task="market data",
         source_url="generated: app/services/ingestion/demo.py", license_terms="Project-generated synthetic data", status="evaluated",
         scope_note="Fictional companies; injected news-return relationships. Pipeline mechanics only.", is_synthetic=True,
         time_coverage=f"{demo_mod.DEMO_START} to {demo_mod.DEMO_END}", labeling_method="n/a"),
    dict(key="demo_synthetic_labeled_news", name="Synthetic labelled credibility news (demo)", task="credibility classification",
         source_url="generated", license_terms="Project-generated synthetic data", status="evaluated", is_synthetic=True,
         scope_note="Template-generated with 8% label noise; never counts toward research targets.", labeling_method="generator labels"),
    dict(key="nifty50_ohlcv", name="Nifty 50 constituents daily OHLCV (Yahoo Finance via yfinance)", task="market data",
         source_url="https://finance.yahoo.com", license_terms="Yahoo terms; personal research use", status="not_downloaded",
         scope_note="Import via Data Sources > yfinance. Static constituent list (survivorship bias).",
         research_target="Out-of-sample net Sharpe > 1.0 (research target)"),
    dict(key="nifty50_index", name="NIFTY 50 index history (^NSEI)", task="benchmark", source_url="https://finance.yahoo.com",
         license_terms="Yahoo terms", status="not_downloaded", scope_note="Benchmark for real-data backtests."),
    dict(key="sp500_ohlcv", name="S&P 500 benchmark (optional)", task="benchmark", source_url="https://finance.yahoo.com",
         license_terms="Yahoo terms", status="not_downloaded", scope_note="Optional cross-market benchmarking."),
    dict(key="financial_phrasebank", name="Financial PhraseBank (Malo et al., 2014)", task="sentiment evaluation",
         source_url="https://huggingface.co/datasets/takala/financial_phrasebank", license_terms="CC BY-NC-SA 3.0",
         status="not_downloaded", scope_note="Sentence-level financial sentiment; evaluates sentiment only, not credibility.",
         labeling_method="annotator agreement levels"),
    dict(key="fakenewsnet", name="FakeNewsNet (PolitiFact + GossipCop)", task="credibility classification",
         source_url="https://github.com/KaiDMML/FakeNewsNet", license_terms="See repository; Twitter content restrictions",
         status="not_downloaded", scope_note="Political/celebrity news. Not financial; results do not establish financial misinformation detection.",
         research_target="Accuracy >= 85% on the specified evaluation setup", labeling_method="fact-checker labels"),
    dict(key="liar", name="LIAR (Wang, 2017)", task="credibility classification", source_url="https://www.cs.ucsb.edu/~william/data/liar_dataset.zip",
         license_terms="Research use; see source", status="not_downloaded",
         scope_note="Political statements with 6 truthfulness labels; half-true excluded by the default label mapping.",
         labeling_method="PolitiFact ratings"),
    dict(key="nse_bse_announcements", name="NSE/BSE corporate announcements", task="evidence retrieval",
         source_url="https://www.nseindia.com / https://www.bseindia.com", license_terms="Exchange website terms; use authorised feeds",
         status="not_downloaded", scope_note="Primary-source evidence. Upload as evidence CSV from an authorised source."),
    dict(key="sebi_orders", name="SEBI enforcement orders", task="evidence retrieval", source_url="https://www.sebi.gov.in/enforcement/orders",
         license_terms="SEBI website terms", status="not_downloaded", scope_note="Regulatory evidence; documented enforcement cases."),
    dict(key="indian_fin_misinfo", name="Indian financial misinformation dataset (to be constructed)", task="credibility classification",
         source_url="", license_terms="To be defined", status="unavailable",
         scope_note="Does not exist yet. Build via analyst-feedback review workflow + documented labelling guidelines.",
         research_target="Macro-F1 >= 0.80 on held-out data", labeling_method="planned: dual annotation + adjudication"),
]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-model", action="store_true")
    ap.add_argument("--activate-demo-model", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--public", action="store_true", help="public demo: one shared low-privilege demo account only")
    args = ap.parse_args(argv)
    s = get_settings()
    demo_users = [(e, p, n, "user") for e, p, n, _ in DEMO_USERS[:1]] if args.public else DEMO_USERS
    if args.public and args.activate_demo_model:
        sys.exit("--activate-demo-model is not allowed with --public (activation affects every user).")
    if s.app_env == "production" and not (args.force or args.public):
        sys.exit("Refusing to seed demo accounts in production (use --force if you really mean it).")
    t0 = time.time()
    print("Running migrations...")
    run_migrations()
    with session_scope() as db:
        sync_sources(db)
        if db.scalar(select(Symbol.id).where(Symbol.is_demo.is_(True)).limit(1)) is None:
            print("Loading synthetic demo dataset (prices, news, evidence; runs the credibility pipeline)...")
            shown: set[int] = set()

            def show(frac: float, msg: str) -> None:
                step = int(frac * 10)
                if step not in shown:
                    shown.add(step)
                    print(f"   {frac:4.0%} {msg}")

            print("  ", load_demo_dataset(db, progress=show))
        else:
            print("Demo dataset already present; skipping.")
    with session_scope() as db:
        for r in REGISTRY:
            e = db.scalar(select(DatasetRegistryEntry).where(DatasetRegistryEntry.key == r["key"]))
            if e is None:
                db.add(DatasetRegistryEntry(**r))
        print("Dataset registry ready.")
        samples = {}
        for name, kind, df, desc in (
            ("Demo dirty OHLCV sample", "ohlcv", demo_mod.generate_dirty_ohlcv_sample(),
             "SYNTHETIC: injected bad tick, impossible OHLC, missing values, duplicates, mixed dates, invalid ticker, bonus-issue jump."),
            ("Demo synthetic labelled news", "labeled_news", demo_mod.generate_labeled_news(),
             "SYNTHETIC labelled credibility examples (8% label noise). For pipeline demonstration only."),
        ):
            existing = db.scalar(select(Dataset).where(Dataset.name == name, Dataset.user_id.is_(None)))
            if existing is None:
                existing = store_upload(db, user_id=None, filename=f"{name.lower().replace(' ', '_')}.csv", raw=df.to_csv(index=False).encode(),
                                        name=name, kind=kind, description=desc, is_demo=True, origin="demo")
            samples[kind] = existing
        print("Sample datasets ready.")
        users = {}
        for email, pw, name, role in demo_users:
            u = db.scalar(select(User).where(User.email == email))
            if u is None:
                u = User(email=email, full_name=name, password_hash=hash_password(pw), role=role, is_demo=True, email_verified=True)
                db.add(u)
                db.flush()
                db.add(UserPreferences(user_id=u.id, settings=Preferences().model_dump()))
            users[email] = u
        demo = users["demo@finsight.example"]
        if not db.scalar(select(Portfolio.id).where(Portfolio.user_id == demo.id)):
            bench = db.scalar(select(Symbol.id).where(Symbol.ticker == demo_mod.INDEX_TICKER))
            p = Portfolio(user_id=demo.id, name="Demo research portfolio", description="Simulated paper portfolio on synthetic DEMO data",
                          initial_capital=1_000_000, cash=1_000_000, data_mode="demo", benchmark_symbol_id=bench, max_position_weight=0.3)
            db.add(p)
            db.flush()
            paper.snapshot(db, p, note="created")
            for tk, qty in (("BHARATGRID", 60), ("EKAMSOFT", 90), ("GANGAFOODS", 150)):
                sym = db.scalar(select(Symbol).where(Symbol.ticker == tk, Symbol.is_demo.is_(True)))
                px = paper.latest_price(db, sym)
                q = max(1, int(150_000 / px[0])) if px else qty
                paper.place_order(db, p, sym, "BUY", q, source="manual", note="seed")
            wl = Watchlist(user_id=demo.id, name="Demo watchlist")
            db.add(wl)
            db.flush()
            for tk in ("AARAVINFRA", "JALVAYU", "DHRUVBANK", "INDUSSTEEL"):
                sid = db.scalar(select(Symbol.id).where(Symbol.ticker == tk, Symbol.is_demo.is_(True)))
                db.add(WatchlistItem(watchlist_id=wl.id, symbol_id=sid))
            jal = db.scalar(select(Symbol.id).where(Symbol.ticker == "JALVAYU"))
            db.add(AlertRule(user_id=demo.id, name="Jalvayu credibility watch", alert_type="credibility_change", symbol_id=jal))
            db.add(AlertRule(user_id=demo.id, name="Portfolio drawdown 10%", alert_type="drawdown", portfolio_id=p.id, threshold=10))
            db.add(AlertRule(user_id=demo.id, name="Backtest finished", alert_type="backtest_complete"))
            db.add(Experiment(user_id=demo.id, name="Credibility gate ablation (demo)", tags=["demo", "ablation"],
                              hypothesis="Shrinking exposure when credibility confidence is low reduces drawdowns after fabricated news.",
                              description="Compare rule_based / PPO with and without the gate on synthetic data. Mechanics only."))
        label = "(shared public demo account)" if args.public else "(DEVELOPMENT ONLY)"
        print("Demo accounts ready:", ", ".join(f"{e} / {p}" for e, p, _, _ in demo_users), label)
    if not args.skip_model:
        with session_scope() as db:
            if db.scalar(select(ModelVersion.id).where(ModelVersion.family == "credibility", ModelVersion.training_data_is_synthetic.is_(True))) is None:
                print("Training demo credibility classifier on SYNTHETIC labels...")
                from app.services.credibility.training import activate_credibility_model, run_credibility_training

                demo_user = db.scalar(select(User).where(User.email == "demo@finsight.example"))
                ds = db.scalar(select(Dataset).where(Dataset.kind == "labeled_news", Dataset.user_id.is_(None)))
                run = TrainingRun(user_id=demo_user.id, family="credibility", algorithm="logreg", seed=42, status="running",
                                  config={"dataset_id": ds.id, "C": 1.0, "registry_key": "demo_synthetic_labeled_news"}, logs=["seed script"])
                db.add(run)
                db.flush()
                mv = run_credibility_training(db, run, lambda f, m: None)
                mv.user_id = None  # shared model
                run.status = "succeeded"
                run.finished_at = utcnow()
                t = mv.metrics["test"]
                print(f"   synthetic test accuracy={t['accuracy']:.3f} macro-F1={t['macro_f1']:.3f} ECE={t['ece']:.3f} (SYNTHETIC, not a research result)")
                if args.activate_demo_model:
                    activate_credibility_model(db, mv)
                    print("   activated (re-run the 'reprocess news' job to re-assess articles)")
    print(f"Done in {time.time() - t0:.1f}s. Start the app and sign in with demo@finsight.example.")


if __name__ == "__main__":
    main()
