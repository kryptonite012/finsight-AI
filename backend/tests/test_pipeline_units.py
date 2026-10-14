"""Unit tests: cleaning, claims, evidence, aggregation, statistics, security helpers, time handling."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app.core.timeutil import decision_cutoff
from app.security.passwords import hash_password, password_problems, verify_password
from app.security.safety import (
    UnsafeURLError,
    assert_public_http_url,
    csv_safe,
    resolve_inside,
    safe_filename,
)
from app.security.tokens import create_access_token, decode_access_token
from app.services.backtesting.statistics import bootstrap_ci, deflated_sharpe_ratio, paired_sharpe_test
from app.services.cleaning.engine import (
    CleaningConfig,
    clean_news,
    clean_ohlcv,
    normalize_ticker,
    parse_dates,
)
from app.services.credibility.claims import extract_claims, extract_quantities
from app.services.credibility.evidence import EvidenceCandidate, verify_claims
from app.services.credibility.text import content_hash, hamming, simhash
from app.services.sentiment.aggregation import AggregationParams, ArticleSignal, aggregate


# ------------------------------------------------------------------ cleaning
def _ohlcv(n=60, seed=1):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=n)
    p = 100 * np.cumprod(1 + rng.normal(0, 0.01, n))
    return pd.DataFrame({"Date": dates.strftime("%Y-%m-%d"), "Ticker": "abc.ns", "Open": p, "High": p * 1.01, "Low": p * 0.99,
                         "Close": p, "Volume": 1000})


def test_bad_tick_repaired_genuine_move_kept():
    df = _ohlcv()
    df.loc[20, "Close"] *= 5
    df.loc[40:, ["Open", "High", "Low", "Close"]] *= 1.4  # persistent jump
    res = clean_ohlcv(df, CleaningConfig())
    issues = {(a.issue, a.action) for a in res.audit}
    assert ("bad_tick", "corrected") in issues
    assert ("extreme_return", "flagged") in issues
    # genuine move remains in cleaned data
    assert res.cleaned["close"].iloc[45] == pytest.approx(df["Close"].iloc[45])
    # validated copy is untouched by corrections; raw value kept in audit
    assert res.validated["close"].iloc[20] == pytest.approx(df["Close"].iloc[20])
    bt = next(a for a in res.audit if a.issue == "bad_tick")
    assert float(bt.original_value) == pytest.approx(df["Close"].iloc[20])


def test_jump_near_announcement_is_explained_not_repaired():
    """Paper Algorithm 1: a flagged return is not repaired if an announcement exists within one trading day."""
    df = _ohlcv()
    df.loc[20, "Close"] *= 5
    day = df.loc[20, "Date"]
    res = clean_ohlcv(df, CleaningConfig(announcement_dates={"ABC.NS": [day]}))
    issues = {(a.issue, a.action) for a in res.audit}
    assert ("explained_jump", "flagged") in issues and ("bad_tick", "corrected") not in issues
    assert res.cleaned["close"].iloc[20] == pytest.approx(df["Close"].iloc[20])


def test_generic_cleaning_mode_for_ablation_a7():
    df = _ohlcv()
    df.loc[20, "Close"] *= 5
    df.loc[30, "Close"] = np.nan
    res = clean_ohlcv(df, CleaningConfig.from_dict({"mode": "generic"}))
    issues = {(a.issue, a.action) for a in res.audit}
    assert ("zscore_clip", "corrected") in issues and ("bad_tick", "corrected") not in issues
    assert ("missing_value", "corrected") in issues and not np.isnan(res.cleaned["close"].iloc[30])
    with pytest.raises(ValueError):
        CleaningConfig.from_dict({"mode": "magic"})


def test_missing_sessions_flagged_not_filled():
    df = _ohlcv().drop(index=[10, 11]).reset_index(drop=True)
    res = clean_ohlcv(df, CleaningConfig())
    assert res.summary["missing_sessions_detected"] == 2
    assert len(res.cleaned) == len(df)  # nothing fabricated


def test_duplicates_ohlc_invalid_rows_and_timestamps():
    df = _ohlcv()
    df = pd.concat([df, df.iloc[[3]]], ignore_index=True)
    df.loc[5, "High"] = df.loc[5, "Low"] * 0.5
    df.loc[7, "Close"] = -1
    df.loc[8, "Date"] = "not a date"
    res = clean_ohlcv(df, CleaningConfig())
    s = res.summary
    assert s["duplicates_merged"] == 1
    assert s["invalid_records"] == 2
    assert ("impossible_ohlc", "corrected") in {(a.issue, a.action) for a in res.audit}
    row = res.cleaned.iloc[4]
    assert row["high"] >= max(row["open"], row["close"])


def test_corporate_action_adjustment_only_when_supplied():
    df = _ohlcv()
    df.loc[30:, ["Open", "High", "Low", "Close"]] /= 2
    flagged = clean_ohlcv(df, CleaningConfig())
    assert any(a.issue == "possible_corporate_action" for a in flagged.audit)
    ex = df.loc[30, "Date"]
    adj = clean_ohlcv(df, CleaningConfig(corporate_actions=[{"ticker": "ABC", "ex_date": ex, "ratio": 2}]))
    assert any(a.issue == "corporate_action_adjustment" and a.action == "corrected" for a in adj.audit)
    r = adj.cleaned["close"].iloc[30] / adj.cleaned["close"].iloc[29] - 1
    assert abs(r) < 0.1


def test_schema_mismatch_raises():
    with pytest.raises(ValueError, match="Schema mismatch"):
        clean_ohlcv(pd.DataFrame({"foo": [1]}), CleaningConfig())
    with pytest.raises(ValueError):
        CleaningConfig.from_dict({"missing_price_strategy": "invent"})


def test_mixed_date_formats_and_ticker_normalisation():
    s, _, counts = parse_dates(pd.Series(["2024-03-01", "02/03/2024", "2024-03-04T10:00:00+00:00", "bad"]), True, "Asia/Kolkata")
    assert s.iloc[1] == date(2024, 3, 2)  # day-first
    assert pd.isna(s.iloc[3])
    assert len(counts) >= 2
    assert normalize_ticker("nse:reliance") == "RELIANCE" and normalize_ticker("INFY.NS") == "INFY"


def test_news_dedup_exact_and_near():
    df = pd.DataFrame({"title": ["Company A wins order", "Company A wins order", "Company A wins a big order today", "Other"],
                       "body": ["Text about A order worth 100 crore", "Text about A order worth 100 crore",
                                "Text about A order worth 100 crore", "Unrelated"]})
    res = clean_news(df, CleaningConfig())
    assert res.summary["duplicates_merged"] == 1
    assert res.summary["near_duplicates_flagged"] >= 1


# ------------------------------------------------------------------ claims, dedup hashing
def test_quantity_normalisation():
    q = {x.unit: x.value for x in extract_quantities("bags Rs 1,200 crore order and $50 million deal, up 12%")}
    assert q["INR_crore"] == 1200
    assert q["USD_million"] == 50
    assert q["percent"] == 12
    assert extract_quantities("Rs 50 lakh")[0].value == pytest.approx(0.5)


def test_claim_extraction_types():
    cl = extract_claims("Acme bags Rs 500 crore order from NHAI", "The company said its profit rose 20% in Q2.")
    types = {c.claim_type for c in cl}
    assert "contract_order" in types and "earnings" in types


def test_simhash_and_hash():
    a = simhash("Acme Infra bags Rs 500 crore order from highways authority for expressway")
    b = simhash("Acme Infra bags Rs 500 crore order from highways authority for an expressway")
    c = simhash("Completely different text about monsoon rainfall and crops")
    assert hamming(a, b) < hamming(a, c)
    assert content_hash("T", "B") == content_hash(" t ", "b")


# ------------------------------------------------------------------ evidence
NOW = datetime(2024, 5, 10, 8, 0, tzinfo=UTC)


def _ev(i, title, body, doc_type="announcement", t=NOW, seen=None):
    return EvidenceCandidate(i, title, body, doc_type, "DEMO Exchange", 1.0, None, t, seen or t)


def test_evidence_supported_contradicted_and_insufficient():
    claims = extract_claims("Acme Infra bags Rs 500 crore order from State Power Board", "")
    sup = verify_claims(claims, [_ev(1, "Acme Infra: receipt of order", "Acme Infra received an order worth Rs 500 crore from State Power Board.")],
                        article_time=NOW, as_of=NOW + timedelta(days=1))
    assert sup.status == "supported" and sup.support_score > 0
    mism = verify_claims(claims, [_ev(1, "Acme Infra: receipt of order", "Acme Infra received an order worth Rs 50 crore from State Power Board.")],
                         article_time=NOW, as_of=NOW + timedelta(days=1))
    assert mism.status == "contradicted"
    clar = verify_claims(claims, [_ev(2, "Acme Infra: clarification", "Acme Infra clarifies it has not received any such order. Reports are baseless.",
                                      "clarification")], article_time=NOW, as_of=NOW + timedelta(days=1))
    assert clar.status == "contradicted"
    none = verify_claims(claims, [_ev(3, "Acme Infra AGM notice", "Annual general meeting scheduled.")], article_time=NOW, as_of=NOW)
    assert none.status == "insufficient_evidence"
    assert verify_claims(claims, [], article_time=NOW, as_of=NOW, coverage_available=False).status == "verification_unavailable"


def test_evidence_respects_first_seen_cutoff():
    claims = extract_claims("Acme Infra bags Rs 500 crore order", "")
    late = _ev(2, "Acme Infra: clarification", "Acme Infra has not received any such order; baseless.", "clarification",
               t=NOW + timedelta(hours=20), seen=NOW + timedelta(hours=20))
    at_first_seen = verify_claims(claims, [late], article_time=NOW, as_of=NOW)
    later = verify_claims(claims, [late], article_time=NOW, as_of=NOW + timedelta(days=2))
    assert at_first_seen.status == "insufficient_evidence"
    assert later.status == "contradicted"


# ------------------------------------------------------------------ aggregation
def _sig(i, age_h, pol, status="verified", conf=0.9, cluster="c", size=1, rel=1.0, assessed=None):
    seen = NOW - timedelta(hours=age_h)
    return ArticleSignal(i, seen, pol, rel, cluster + str(i) if size == 1 else cluster, size, status, conf, assessed or seen)


def test_aggregation_lookahead_and_contradicted_exclusion():
    p = AggregationParams()
    res = aggregate([_sig(1, -2, 1.0), _sig(2, 5, -0.5)], NOW, p)
    assert res.n_articles == 1 and res.signal == pytest.approx(-0.5)  # future article ignored
    res = aggregate([_sig(1, 5, 1.0, status="contradicted"), _sig(2, 5, -0.5)], NOW, p)
    assert res.signal == pytest.approx(-0.5)
    unf = aggregate([_sig(1, 5, 1.0, status="contradicted"), _sig(2, 5, -0.5)], NOW, p, mode="unfiltered")
    assert unf.signal == pytest.approx(0.25)


def test_aggregation_syndication_counted_once():
    p = AggregationParams()
    synd = [_sig(i, 5, 1.0, cluster="x", size=4) for i in range(4)]
    res = aggregate([*synd, _sig(9, 5, -1.0)], NOW, p)
    assert res.signal == pytest.approx(0.0, abs=1e-9)


def test_aggregation_recency_and_unverified_weight():
    p = AggregationParams(half_life_days=1.0)
    res = aggregate([_sig(1, 1, 1.0), _sig(2, 48, -1.0)], NOW, p)
    assert res.signal > 0.4
    unv = aggregate([_sig(1, 5, 1.0, status="unverified", conf=0.9), _sig(2, 5, -1.0, conf=0.9)], NOW, p, mode="status")
    assert unv.signal < 0  # legacy status rule: unverified down-weighted (0.4) vs verified (0.9)
    assert aggregate([], NOW, p).credibility_confidence is None


def test_aggregation_equation1_hard_threshold_and_cbar_includes_rejected():
    """Paper Eq. 1: items with c_k < theta never move S, survivors are weighted by c_k; cbar includes every item."""
    p = AggregationParams(theta=0.5)
    items = [_sig(1, 5, 1.0, conf=0.9), _sig(2, 5, -1.0, conf=0.6), _sig(3, 5, 1.0, conf=0.2)]
    res = aggregate(items, NOW, p)
    assert res.signal == pytest.approx((0.9 - 0.6) / (0.9 + 0.6))
    assert res.credibility_confidence == pytest.approx((0.9 + 0.6 + 0.2) / 3)  # rejected item lowers cbar
    hard = aggregate(items, NOW, p, mode="hard")
    assert hard.signal == pytest.approx(0.0)  # survivors at weight 1: +1 and -1 cancel
    loud_fake = aggregate([_sig(1, 5, 1.0, conf=0.49)], NOW, p)
    assert loud_fake.signal == 0.0 and loud_fake.contributions[0]["rejected"]


def test_assessment_not_available_before_cutoff_is_ignored():
    res = aggregate([_sig(1, 5, 1.0, assessed=NOW + timedelta(hours=1))], NOW, AggregationParams())
    assert res.n_articles == 0


# ------------------------------------------------------------------ statistics
def test_dsr_decreases_with_more_trials():
    r = np.random.default_rng(1).normal(0.0008, 0.01, 500)
    trials = list(np.random.default_rng(2).normal(0.5, 0.4, 50))
    few = deflated_sharpe_ratio(r, trials[:2], 2)
    many = deflated_sharpe_ratio(r, trials, 50)
    assert few["available"] and many["available"]
    assert many["dsr"] < few["dsr"]


def test_bootstrap_and_paired():
    r = np.random.default_rng(3).normal(0.001, 0.01, 300)
    lo, hi = bootstrap_ci(r, lambda x: float(np.mean(x)), n_boot=300)
    assert lo < r.mean() < hi
    assert bootstrap_ci(r[:10], np.mean) == (None, None)
    pt = paired_sharpe_test(r + 0.002, r, n_boot=200)
    assert pt["available"] and pt["sharpe_diff"] > 0 and pt["p_value_bootstrap_one_sided"] < 0.5


# ------------------------------------------------------------------ security
def test_passwords_and_tokens():
    h = hash_password("CorrectHorse9battery")
    assert h.startswith("$argon2") and verify_password("CorrectHorse9battery", h) and not verify_password("nope", h)
    assert password_problems("short") and not password_problems("longenough123")
    tok, _ = create_access_token(5, "user")
    assert decode_access_token(tok)["sub"] == "5"


def test_csv_formula_injection_and_paths(tmp_path):
    assert csv_safe("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert csv_safe("+cmd") == "'+cmd" and csv_safe("-1.5") == "-1.5" and csv_safe(3) == 3 and csv_safe("ok") == "ok"
    assert safe_filename("../../etc/passwd") == "passwd"
    with pytest.raises(ValueError):
        resolve_inside(tmp_path, tmp_path / ".." / "x")


def test_ssrf_guard():
    for bad in ("file:///etc/passwd", "http://127.0.0.1/x", "http://localhost:8000", "http://10.0.0.1", "http://169.254.169.254/latest"):
        with pytest.raises(UnsafeURLError):
            assert_public_http_url(bad)
    assert assert_public_http_url("https://8.8.8.8/x") == "https://8.8.8.8/x"


def test_decision_cutoff_is_ist_close():
    c = decision_cutoff(date(2024, 3, 1))
    assert c.tzinfo is not None and c.hour == 10 and c.minute == 0  # 15:30 IST == 10:00 UTC
