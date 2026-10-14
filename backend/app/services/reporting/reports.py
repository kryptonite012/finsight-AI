"""Research report assembly and export (JSON, CSV, PDF).

Every report distinguishes actual results, synthetic demonstrations and unverified research targets.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fpdf import FPDF
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Backtest,
    CleaningJob,
    CredibilityAssessment,
    Dataset,
    DatasetRegistryEntry,
    ModelVersion,
    NewsArticle,
    Report,
)
from app.security.safety import csv_safe
from app.services.portfolio.costs import list_schedules
from app.services.sentiment.models import sentiment_status

LIMITATIONS = [
    "Demo-mode data is synthetic; it contains an injected news-to-return relationship and cannot support claims about real markets.",
    "Static Nifty 50 constituent list introduces survivorship bias unless historical membership data is supplied.",
    "Free/unofficial data providers may be delayed, revised or incomplete; corporate-action adjustments depend on the provider.",
    "Transaction-cost schedules are configurable models of statutory charges and must be verified against current regulations.",
    "Credibility outputs are model assessments with uncertainty, not factual determinations about any company, person or publisher.",
    "Absence of a matching filing is treated as insufficient evidence, never as proof of falsity.",
    "RL policies are trained with limited compute; results vary by seed and are reported with all seeds disclosed.",
    "Execution is simulated (next-open fills with slippage); market impact and liquidity constraints are simplified.",
]


def research_targets(db: Session) -> list[dict[str, Any]]:
    out = []
    models = db.scalars(select(ModelVersion).where(ModelVersion.family == "credibility", ModelVersion.provenance == "trained_by_project")).all()

    def best(key: str, metric: str) -> tuple[float | None, ModelVersion | None]:
        cands = [(m.metrics.get("test", {}).get(metric), m) for m in models
                 if m.metrics.get("registry_key") == key and not m.training_data_is_synthetic]
        cands = [c for c in cands if c[0] is not None]
        return max(cands, key=lambda c: c[0]) if cands else (None, None)

    acc, m1 = best("fakenewsnet", "accuracy")
    out.append({"target": "Accuracy >= 85% on the specified FakeNewsNet evaluation setup", "threshold": 0.85, "actual": acc,
                "status": "Not evaluated" if acc is None else ("Met" if acc >= 0.85 else "Not met"),
                "evidence": f"model {m1.version}" if m1 else None,
                "missing_dependency": None if acc is not None else "FakeNewsNet data must be obtained under its terms, uploaded with registry_key=fakenewsnet, and trained/evaluated.",
                "scope_note": "FakeNewsNet is general (political/celebrity) news; meeting this target says nothing about financial misinformation."})
    f1, m2 = best("indian_fin_misinfo", "macro_f1")
    out.append({"target": "Macro-F1 >= 0.80 on a held-out Indian financial misinformation dataset", "threshold": 0.80, "actual": f1,
                "status": "Not evaluated" if f1 is None else ("Met" if f1 >= 0.80 else "Not met"),
                "evidence": f"model {m2.version}" if m2 else None,
                "missing_dependency": None if f1 is not None else "A reviewed, labelled Indian financial misinformation dataset does not exist in this installation.",
                "scope_note": "Synthetic demo labels never count toward this target."})
    real_bts = db.scalars(select(Backtest).where(Backtest.status == "succeeded", Backtest.data_mode == "real")).all()
    sharpe_vals = [(b.summary.get("metrics", {}).get("ppo_credibility", {}).get("sharpe"), b) for b in real_bts]
    sharpe_vals = [s for s in sharpe_vals if s[0] is not None]
    sv = max(sharpe_vals, key=lambda s: s[0]) if sharpe_vals else (None, None)
    out.append({"target": "Out-of-sample net Sharpe > 1.0 (full pipeline, real data)", "threshold": 1.0, "actual": sv[0],
                "status": "Not evaluated" if sv[0] is None else ("Met" if sv[0] > 1.0 else "Not met"),
                "evidence": f"backtest #{sv[1].id} (best of {len(sharpe_vals)} real-data runs; see DSR for multiple-testing adjustment)" if sv[1] else None,
                "missing_dependency": None if sv[0] is not None else "No walk-forward backtest of ppo_credibility on real market data has been run (demo runs excluded).",
                "scope_note": "Reported value is the best run; the Deflated Sharpe Ratio in that backtest accounts for the number of trials."})
    evaluated = db.scalars(select(DatasetRegistryEntry).where(DatasetRegistryEntry.status == "evaluated", DatasetRegistryEntry.is_synthetic.is_(False))).all()
    out.append({"target": "Evaluation across >= 5 real financial datasets", "threshold": 5, "actual": len(evaluated),
                "status": "Met" if len(evaluated) >= 5 else ("Not evaluated" if not evaluated else "Not met"),
                "evidence": ", ".join(e.key for e in evaluated) or None,
                "missing_dependency": None if len(evaluated) >= 5 else "Register and evaluate additional real datasets (see Research datasets registry).",
                "scope_note": "Synthetic datasets are excluded."})
    return out


def credibility_overview(db: Session) -> dict[str, Any]:
    status_counts = dict(db.execute(select(CredibilityAssessment.status, func.count()).group_by(CredibilityAssessment.status)).all())
    evidence_counts = dict(db.execute(select(CredibilityAssessment.evidence_status, func.count()).group_by(CredibilityAssessment.evidence_status)).all())
    # synthetic sanity check: latest assessment per demo article vs generator labels
    rows = db.execute(select(NewsArticle.demo_label, CredibilityAssessment.status, CredibilityAssessment.id)
                      .join(CredibilityAssessment, CredibilityAssessment.article_id == NewsArticle.id)
                      .where(NewsArticle.is_demo.is_(True), NewsArticle.demo_label.is_not(None))).all()
    latest: dict[int, tuple[str, str]] = {}
    for label, status, cid in rows:
        latest[cid] = (label, status)
    c = Counter(latest.values())
    flagged = {"suspect", "contradicted"}
    nc_total = sum(v for (lab, _), v in c.items() if lab == "not_credible")
    cr_total = sum(v for (lab, _), v in c.items() if lab == "credible")
    synthetic = None
    if nc_total and cr_total:
        synthetic = {
            "label": "SYNTHETIC sanity check (generator labels) — not a research result",
            "not_credible_flagged_rate": sum(v for (lab, st), v in c.items() if lab == "not_credible" and st in flagged) / nc_total,
            "credible_false_flag_rate": sum(v for (lab, st), v in c.items() if lab == "credible" and st in flagged) / cr_total,
            "credible_verified_rate": sum(v for (lab, st), v in c.items() if lab == "credible" and st == "verified") / cr_total,
            "n": nc_total + cr_total,
        }
    active = db.scalar(select(ModelVersion).where(ModelVersion.family == "credibility", ModelVersion.is_active.is_(True)))
    return {"status_counts": status_counts, "evidence_status_counts": evidence_counts, "synthetic_sanity_check": synthetic,
            "active_model": None if not active else {"name": active.name, "version": active.version, "provenance": active.provenance,
                                                      "training_data": active.training_data, "synthetic_training_data": active.training_data_is_synthetic,
                                                      "test_metrics": {k: active.metrics.get("test", {}).get(k) for k in ("accuracy", "macro_f1", "ece", "brier")}},
            "fallback_model": None if active else "heuristic baseline (uncalibrated)"}


def build_report(db: Session, user_id: int, title: str, backtest_id: int | None, cleaning_job_id: int | None) -> dict[str, Any]:
    s = get_settings()
    content: dict[str, Any] = {"title": title, "generated_at": datetime.now(UTC).isoformat(), "app_version": s.app_version,
                               "pipeline_version": s.pipeline_version, "sections": {}}
    sec = content["sections"]
    classification = set()
    datasets = db.scalars(select(Dataset).where((Dataset.user_id == user_id) | (Dataset.user_id.is_(None)))).all()
    sec["datasets"] = [{"id": d.id, "name": d.name, "kind": d.kind, "rows": d.row_count, "sha256": d.sha256[:16], "origin": d.origin,
                        "synthetic": d.is_demo} for d in datasets]
    sec["provenance"] = {"timestamps": "All timestamps timezone-aware (UTC storage; Asia/Kolkata for decision cutoffs at 15:30 IST).",
                         "news": "Each article stores source, URL, publisher time, first-seen time, ingestion time, content hash and pipeline version.",
                         "point_in_time": "Backtests use first_seen_at <= decision cutoff and the latest credibility assessment with as_of <= cutoff."}
    if cleaning_job_id:
        cj = db.get(CleaningJob, cleaning_job_id)
        if cj and cj.user_id == user_id:
            ds = db.get(Dataset, cj.dataset_id)
            sec["cleaning"] = {"job_id": cj.id, "dataset": ds.name if ds else None, "summary": cj.summary, "column_quality": cj.column_quality}
            classification.add("synthetic" if ds and ds.is_demo else "user")
    sec["credibility"] = credibility_overview(db)
    sec["sentiment"] = {"model": sentiment_status(), "note": "Sentiment and credibility are separate outputs; sentiment never implies truthfulness."}
    sec["portfolio_methodology"] = {
        "timing": "Decide after close t with information available at 15:30 IST; execute at open t+1 with slippage; mark to market at close.",
        "constraints": "Long-only, no leverage, whole shares, max position weight, max exposure, cash reserve, optional turnover cap.",
        "gate": "g = clip((c̄ - c_low)/(c_high - c_low), g_min, 1); w_exec = g·w_policy + (1-g)·w_cash.",
        "reward": "log(1 + R_net) − γ_dd·max(0, ΔDD); costs included.",
    }
    sec["transaction_costs"] = list_schedules()
    if backtest_id:
        bt = db.get(Backtest, backtest_id)
        if bt and bt.user_id == user_id and bt.status == "succeeded":
            classification.add("synthetic" if bt.data_mode == "demo" else "real")
            sec["backtest"] = {"id": bt.id, "name": bt.name, "data_classification": bt.summary.get("data_classification"), "seed": bt.seed,
                               "code_version": bt.code_version, "test_period": bt.summary.get("test_period"), "labels": bt.summary.get("labels"),
                               "metrics": bt.summary.get("metrics"), "benchmark": bt.summary.get("benchmark"), "folds": bt.folds,
                               "statistics": {k: v for k, v in bt.statistics.items() if k != "seed_variability"},
                               "seed_variability": bt.statistics.get("seed_variability"), "unavailable": bt.summary.get("unavailable"),
                               "warnings": bt.warnings, "config": bt.config}
    sec["models"] = [{"name": m.name, "family": m.family, "version": m.version, "provenance": m.provenance, "lifecycle": m.lifecycle,
                      "active": m.is_active, "synthetic_training_data": m.training_data_is_synthetic}
                     for m in db.scalars(select(ModelVersion).where((ModelVersion.user_id == user_id) | (ModelVersion.user_id.is_(None)))).all()]
    sec["research_targets"] = research_targets(db)
    sec["limitations"] = LIMITATIONS
    content["data_classification"] = "mixed" if len(classification) > 1 else (classification.pop() if classification else "none")
    return content


def _latin(s: Any) -> str:
    t = str(s).replace("₹", "INR ").replace("c̄", "c_bar").replace("γ", "gamma").replace("·", "*").replace("−", "-").replace("→", "->")
    t = t.replace("≥", ">=").replace("≤", "<=").replace("—", "-").replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"')
    return t.encode("latin-1", "replace").decode("latin-1")


def _fmt(v: Any) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.4f}"
    return str(v)


def render_pdf(report: Report, path: Path) -> Path:
    c = report.content
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(0, 9, _latin(c["title"]), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.multi_cell(0, 5, _latin(f"Generated {c['generated_at']} | app {c['app_version']} | pipeline {c['pipeline_version']}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(180, 60, 0)
    pdf.multi_cell(0, 5, _latin(f"Data classification: {c.get('data_classification', 'n/a').upper()}. Simulated research output - not investment advice."),
                   new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)

    def h(t: str) -> None:
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 12)
        pdf.multi_cell(0, 7, _latin(t), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)

    def p(t: str) -> None:
        pdf.multi_cell(0, 5, _latin(t), new_x="LMARGIN", new_y="NEXT")

    s = c["sections"]
    h("Research targets")
    for t in s.get("research_targets", []):
        p(f"- {t['target']}: {t['status']} (actual: {_fmt(t['actual'])}). {t.get('missing_dependency') or ''}")
    if "backtest" in s:
        b = s["backtest"]
        h(f"Backtest #{b['id']}: {b['name']} [{b['data_classification']}]")
        p(f"Out-of-sample test period: {b['test_period']}; seed {b['seed']}; code {b['code_version']}")
        for key, m in (b.get("metrics") or {}).items():
            p(f"{(b.get('labels') or {}).get(key, key)}: Sharpe {_fmt(m.get('sharpe'))}, ann. return {_fmt(m.get('annualized_return'))}, "
              f"max DD {_fmt(m.get('max_drawdown'))}, costs {_fmt(m.get('total_costs'))}, turnover {_fmt(m.get('total_turnover'))}")
        dsr = (b.get("statistics") or {}).get("dsr", {})
        if dsr:
            h("Deflated Sharpe Ratio")
            for key, d in dsr.items():
                if d.get("available"):
                    p(f"{key}: DSR {d['dsr']:.3f} (trials {d['n_trials']}, SR {d['observed_sharpe_annualized']:.2f} vs benchmark {d['benchmark_sharpe_annualized']:.2f})")
        for w in b.get("warnings") or []:
            p(f"Warning: {w}")
    if "cleaning" in s:
        h("Data cleaning")
        for k, v in (s["cleaning"]["summary"] or {}).items():
            if not isinstance(v, dict | list):
                p(f"{k}: {v}")
    h("Credibility")
    cr = s.get("credibility", {})
    p(f"Status counts: {cr.get('status_counts')}")
    p(f"Evidence status counts: {cr.get('evidence_status_counts')}")
    if cr.get("synthetic_sanity_check"):
        sc = cr["synthetic_sanity_check"]
        p(f"{sc['label']}: misinformation flagged {sc['not_credible_flagged_rate']:.1%}, credible falsely flagged {sc['credible_false_flag_rate']:.1%} (n={sc['n']})")
    p(f"Active model: {cr.get('active_model') or cr.get('fallback_model')}")
    h("Sentiment")
    p(str(s.get("sentiment")))
    h("Portfolio methodology")
    for k, v in s.get("portfolio_methodology", {}).items():
        p(f"{k}: {v}")
    h("Transaction-cost assumptions")
    for sch in s.get("transaction_costs", []):
        p(f"{sch['name']}: {sch['description']} versions: {[v['version'] for v in sch['versions']]}")
    h("Limitations")
    for item in s.get("limitations", []):
        p(f"- {item}")
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


def metrics_csv(report: Report) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["strategy", "label", "metric", "value", "ci_low", "ci_high"])
    b = report.content.get("sections", {}).get("backtest")
    if b:
        for key, m in (b.get("metrics") or {}).items():
            for mk, mv in m.items():
                if isinstance(mv, dict | list):
                    continue
                ci = (m.get("ci") or {}).get(mk) or [None, None]
                w.writerow([csv_safe(key), csv_safe((b.get("labels") or {}).get(key, key)), mk, mv, ci[0], ci[1]])
    for t in report.content.get("sections", {}).get("research_targets", []):
        w.writerow(["research_target", csv_safe(t["target"]), t["status"], t["actual"], "", ""])
    return buf.getvalue()
