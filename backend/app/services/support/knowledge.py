"""Help-center knowledge base and retrieval-based support assistant.

The assistant is a transparent TF-IDF search over the articles below. It does not generate free text and is
labelled as automated; anything it cannot answer is routed to a human support ticket.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

ARTICLES: list[dict[str, Any]] = [
    {"slug": "live-market", "category": "Markets", "title": "Live NSE and BSE prices, indices and company news",
     "body": "Markets shows NIFTY 50, SENSEX, Bank Nifty and sector indices, market breadth, top gainers and losers and market news. "
             "All Stocks lists every company listed on NSE and BSE; search by name, ticker, ISIN or BSE code and open any stock for a live "
             "price, intraday and daily charts, key statistics and company news. Live prices come from a public source and may be delayed: "
             "every quote shows its exchange time. Official closing prices come from the NSE and BSE bhavcopy each evening. Market hours are "
             "09:15 to 15:30 IST, Monday to Friday. Information only, not investment advice."},
    {"slug": "paper-trading-orders", "category": "Portfolios", "title": "Market, limit and stop-loss paper orders",
     "body": "Click Buy or Sell on a stock page or use the order ticket in Portfolio Simulator. A market order fills immediately at the "
             "latest price plus slippage. A limit order fills only at your price or better and stays open until then. A stop-loss order "
             "becomes a market order once the price crosses the trigger. Open orders fill automatically when a newer price meets the "
             "condition, and can be cancelled from the Orders tab. Paper trading uses virtual money only; nothing is sent to a broker."},
    {"slug": "getting-started", "category": "Getting started", "title": "Getting started with FinSight AI",
     "body": "FinSight AI is a research and education platform. Start on the Overview page. Load the demo dataset from Data Sources "
             "(or Settings) to explore every feature offline. Create a paper portfolio in Portfolio Simulator, run a backtest in the "
             "Backtesting Lab, and read news credibility assessments in News Intelligence. Nothing here is investment advice and no real "
             "orders are ever placed."},
    {"slug": "demo-data", "category": "Data", "title": "What is DEMO data and why is it labelled?",
     "body": "Demo data is a deterministic synthetic dataset of fictional companies listed on a fictional DEMO exchange. Prices, news and "
             "announcements are generated. A DEMO DATA badge is always shown. Demo results show how the pipeline works; they are not "
             "evidence about real markets. Demo records are stored separately and never mixed into real-data backtests."},
    {"slug": "real-data", "category": "Data", "title": "Connecting real market data and news",
     "body": "Go to Data Sources. The NSE/BSE company lists, official closing prices, live quotes and company news are fetched "
             "automatically by the worker; administrators can upload the official exchange files if the server cannot reach them. "
             "Yahoo Finance (yfinance) historical import needs no key. Alpha Vantage, NewsAPI and Reddit "
             "need API keys set as server environment variables (never in the browser). Use Test connection to check status. Import "
             "Nifty 50 history with the historical import control. If a provider fails repeatedly, a circuit breaker pauses it."},
    {"slug": "upload-csv", "category": "Data", "title": "Uploading and cleaning a CSV file",
     "body": "Open the Data Quality Center, drag a CSV file onto the upload area (max size shown on the page). Map your columns to date, "
             "ticker, open, high, low, close, volume. Choose cleaning rules and run the cleaning job. Download the cleaned CSV and the "
             "audit report. Original values are never overwritten: the audit trail shows what was flagged versus corrected."},
    {"slug": "credibility-score", "category": "News & credibility", "title": "How is news credibility assessed?",
     "body": "Each article gets separate outputs: sentiment, model-predicted credibility, evidence status, evidence support, source "
             "reputation, verification coverage and uncertainty. Claims are extracted and compared with primary-source documents such as "
             "exchange announcements. Supported, contradicted, conflicting, insufficient evidence or verification unavailable. A missing "
             "filing is not proof that news is false. A 0-100 score is only shown when the model is calibrated."},
    {"slug": "sentiment-vs-truth", "category": "News & credibility", "title": "Negative sentiment is not misinformation",
     "body": "Sentiment measures tone (positive, negative, neutral). Credibility measures whether a claim appears trustworthy and supported "
             "by evidence. A negative article can be genuine and a positive article can be fabricated. FinSight keeps the two separate."},
    {"slug": "feedback", "category": "News & credibility", "title": "Reporting a wrong credibility classification",
     "body": "Open the article in News Intelligence and use Analyst feedback. Choose a label, add evidence links and a comment. Feedback "
             "is reviewed before it is used; the model is never retrained automatically from single clicks."},
    {"slug": "gate", "category": "Portfolio & AI", "title": "What is the credibility exposure gate?",
     "body": "The policy proposes an allocation; the gate shrinks it toward cash when aggregate credibility confidence is low. "
             "g = clip((c_bar - c_low)/(c_high - c_low), g_min, 1). You can set thresholds in Settings or in a backtest. When there is no "
             "news, a neutral value is used so absence of news is not treated as misinformation."},
    {"slug": "paper-portfolio", "category": "Portfolio & AI", "title": "Paper portfolios and simulated orders",
     "body": "Create a paper portfolio with virtual capital. Orders are simulated at the latest available close plus slippage, with "
             "itemised Indian charges such as STT, stamp duty, exchange fees, SEBI fee and GST. Short selling and leverage are disabled. "
             "Reset requires confirmation. No order is sent to any broker."},
    {"slug": "costs", "category": "Portfolio & AI", "title": "Transaction cost assumptions",
     "body": "Cost schedules are versioned by effective date and configurable in configs/trading_costs.yaml. Default values model "
             "delivery trades on NSE. Verify them against current circulars. Each trade shows a full charge breakdown."},
    {"slug": "backtesting", "category": "Research", "title": "How backtests avoid look-ahead bias",
     "body": "Walk-forward evaluation splits time into train, validation and test windows separated by embargo days. Features are scaled "
             "using training data only. News is only used after its first-seen timestamp. Orders made after the close execute at the next "
             "open. Results include bootstrap confidence intervals, the Deflated Sharpe Ratio, placebo and sensitivity tests."},
    {"slug": "rl-training", "category": "Research", "title": "Training PPO and DQN models",
     "body": "Use Model Training to train PPO (continuous portfolio weights) or DQN (discrete portfolio templates). Training runs in a "
             "background worker; you can leave the page and come back. Models trained here are labelled trained by project. Approve a "
             "model before using it for AI Decisions. A GPU is optional; CPU training works with smaller budgets."},
    {"slug": "research-targets", "category": "Research", "title": "Why do research targets say Not evaluated?",
     "body": "Targets such as 85% FakeNewsNet accuracy or a Sharpe ratio above 1.0 are only marked Met when a real evaluation supports "
             "them. Synthetic demo results never count. The page lists the missing dependency for each target."},
    {"slug": "account-security", "category": "Account", "title": "Account security and passwords",
     "body": "Passwords are hashed with Argon2. Sessions use short-lived access tokens and an HttpOnly refresh cookie. Change your password "
             "in Settings. In development mode, password reset tokens are shown on screen because email delivery is not configured."},
    {"slug": "privacy", "category": "Account", "title": "Privacy and data isolation",
     "body": "Your portfolios, uploads, alerts, backtests, reports and tickets are private to your account. Uploaded symbols are stored in "
             "a private namespace. API keys are server-side only and never shown in the interface or logs."},
    {"slug": "alerts", "category": "Account", "title": "Setting up alerts",
     "body": "Create alerts for price thresholds, large moves, credibility changes, sentiment shifts, portfolio drawdown, provider "
             "failures and job completion. In-app notifications are delivered; email delivery is shown as skipped unless the server has "
             "email configured."},
    {"slug": "not-advice", "category": "Getting started", "title": "Is this investment advice?",
     "body": "No. FinSight AI is a research and educational simulation platform. It does not provide personalised investment "
             "recommendations, does not execute real trades and does not support leverage, derivatives or short selling."},
]


@lru_cache
def _index() -> tuple[TfidfVectorizer, Any]:
    vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
    mat = vec.fit_transform([f"{a['title']} {a['title']} {a['body']}" for a in ARTICLES])
    return vec, mat


def search(query: str, limit: int = 5) -> list[dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return [{**a, "score": None} for a in ARTICLES[:limit]]
    vec, mat = _index()
    sims = cosine_similarity(vec.transform([q]), mat)[0]
    order = sims.argsort()[::-1][:limit]
    return [{**ARTICLES[i], "score": round(float(sims[i]), 4)} for i in order if sims[i] > 0.02]


def assistant_answer(question: str) -> dict[str, Any]:
    hits = search(question, 3)
    if not hits or (hits[0]["score"] or 0) < 0.08:
        return {"answered": False, "kind": "automated_kb_search",
                "message": "I couldn't find a help article that matches. You can open a support ticket and a team member will reply.",
                "articles": hits}
    top = hits[0]
    return {"answered": True, "kind": "automated_kb_search",
            "message": f"From the help center — {top['title']}: {top['body']}", "articles": hits}
