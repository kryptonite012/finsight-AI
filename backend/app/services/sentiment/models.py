"""Financial sentiment models behind one interface.

* ``FinBertSentiment`` — Hugging Face FinBERT (default ``ProsusAI/finbert``), a *pretrained, downloaded*
  sentiment model. It is NOT fine-tuned by this project and it is NOT a fake-news detector.
* ``LexiconSentiment`` — deterministic fallback used when transformers/torch or the model weights are
  unavailable. It is clearly reported as ``is_fallback=True`` everywhere it is used.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Protocol

from app.core.config import get_settings

log = logging.getLogger(__name__)


@dataclass
class SentimentOutput:
    p_positive: float
    p_negative: float
    p_neutral: float
    label: str
    explanation: dict = field(default_factory=dict)

    @property
    def polarity(self) -> float:
        return self.p_positive - self.p_negative


class SentimentModel(Protocol):
    name: str
    version: str
    is_fallback: bool

    def predict(self, texts: list[str]) -> list[SentimentOutput]: ...


_POS = {
    "beat": 1.5, "beats": 1.5, "surge": 1.4, "surges": 1.4, "soar": 1.5, "soars": 1.5, "jump": 1.1, "jumps": 1.1,
    "rally": 1.2, "rallies": 1.2, "gain": 0.9, "gains": 0.9, "growth": 0.9, "grew": 0.9, "profit": 0.8,
    "profits": 0.8, "record": 0.8, "upgrade": 1.3, "upgraded": 1.3, "outperform": 1.2, "strong": 0.9,
    "robust": 0.9, "win": 1.0, "wins": 1.0, "won": 1.0, "awarded": 1.1, "order": 0.4, "contract": 0.5,
    "expansion": 0.8, "expands": 0.8, "dividend": 0.6, "approval": 0.8, "approved": 0.8, "rise": 0.8,
    "rises": 0.8, "rose": 0.8, "higher": 0.6, "improve": 0.8, "improved": 0.8, "improves": 0.8, "positive": 0.7,
    "bullish": 1.2, "buyback": 0.8, "acquire": 0.4, "acquisition": 0.4, "partnership": 0.6, "margin expansion": 1.0,
    "multibagger": 0.8, "guaranteed": 0.5, "rocket": 0.8, "skyrocket": 1.0, "boost": 0.9, "boosts": 0.9,
    "exceeds": 1.2, "exceeded": 1.2, "upbeat": 1.0, "recovery": 0.7, "debt-free": 0.8,
}
_NEG = {
    "miss": 1.4, "misses": 1.4, "missed": 1.4, "plunge": 1.5, "plunges": 1.5, "crash": 1.6, "crashes": 1.6,
    "fall": 0.9, "falls": 0.9, "fell": 0.9, "drop": 0.9, "drops": 0.9, "decline": 0.9, "declines": 0.9,
    "loss": 1.1, "losses": 1.1, "downgrade": 1.3, "downgraded": 1.3, "underperform": 1.2, "weak": 0.9,
    "probe": 1.1, "investigation": 1.1, "fraud": 1.6, "penalty": 1.2, "fine": 0.6, "fined": 1.2, "raid": 1.3,
    "default": 1.4, "defaults": 1.4, "lawsuit": 1.1, "resigns": 0.9, "resignation": 0.9, "slump": 1.3,
    "lower": 0.6, "cut": 0.8, "cuts": 0.8, "warning": 1.0, "bearish": 1.2, "debt": 0.5, "delay": 0.7,
    "delayed": 0.7, "halt": 1.0, "halted": 1.0, "ban": 1.2, "banned": 1.2, "negative": 0.7, "pressure": 0.6,
    "concern": 0.7, "concerns": 0.7, "denies": 0.6, "suspended": 1.2, "insolvency": 1.6, "pledge": 0.6,
}
_NEGATIONS = {"not", "no", "never", "without", "denies", "deny", "denied", "fails", "failed"}
_TOKEN = re.compile(r"[a-z][a-z\-]+")


class LexiconSentiment:
    name = "finsight-lexicon"
    version = "lexicon-1.0"
    is_fallback = True

    def predict(self, texts: list[str]) -> list[SentimentOutput]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> SentimentOutput:
        toks = _TOKEN.findall(text.lower())
        pos = neg = 0.0
        hits: list[dict] = []
        for i, tok in enumerate(toks):
            w_pos, w_neg = _POS.get(tok, 0.0), _NEG.get(tok, 0.0)
            if not (w_pos or w_neg):
                continue
            negated = any(t in _NEGATIONS for t in toks[max(0, i - 3): i])
            if negated:
                w_pos, w_neg = w_neg * 0.7, w_pos * 0.7
            pos += w_pos
            neg += w_neg
            hits.append({"token": tok, "pos": round(w_pos, 2), "neg": round(w_neg, 2), "negated": negated})
        n = max(len(toks), 1)
        scale = 6.0 / math.sqrt(n)
        logits = {"positive": pos * scale, "negative": neg * scale, "neutral": 1.2}
        m = max(logits.values())
        exps = {k: math.exp(v - m) for k, v in logits.items()}
        z = sum(exps.values())
        probs = {k: v / z for k, v in exps.items()}
        label = max(probs, key=lambda k: probs[k])
        return SentimentOutput(
            probs["positive"], probs["negative"], probs["neutral"], label,
            {"method": "lexicon (fallback)", "matched_terms": hits[:20]},
        )


class FinBertSentiment:
    is_fallback = False

    def __init__(self, model_name: str, cache_dir: str, device: str, local_only: bool) -> None:
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.name = model_name
        self.tokenizer = AutoTokenizer.from_pretrained(model_name, cache_dir=cache_dir, local_files_only=local_only)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            model_name, cache_dir=cache_dir, local_files_only=local_only
        )
        import torch

        self._torch = torch
        self.device = "cuda" if device == "auto" and torch.cuda.is_available() else ("cpu" if device == "auto" else device)
        self.model.to(self.device).eval()
        self.labels = {i: lab.lower() for i, lab in self.model.config.id2label.items()}
        self.version = f"{model_name}@{getattr(self.model.config, '_commit_hash', None) or 'local'}"

    def predict(self, texts: list[str]) -> list[SentimentOutput]:
        out: list[SentimentOutput] = []
        for i in range(0, len(texts), 16):
            batch = texts[i: i + 16]
            enc = self.tokenizer(batch, truncation=True, max_length=256, padding=True, return_tensors="pt").to(self.device)
            with self._torch.no_grad():
                probs = self._torch.softmax(self.model(**enc).logits, dim=-1).cpu().numpy()
            for row in probs:
                d = {self.labels[j]: float(p) for j, p in enumerate(row)}
                label = max(d, key=lambda k: d[k])
                out.append(SentimentOutput(d.get("positive", 0.0), d.get("negative", 0.0), d.get("neutral", 0.0),
                                           label, {"method": "finbert"}))
        return out


_model: SentimentModel | None = None
_load_error: str | None = None


def get_sentiment_model() -> SentimentModel:
    global _model, _load_error
    if _model is not None:
        return _model
    s = get_settings()
    if s.sentiment_backend in ("auto", "finbert"):
        try:
            _model = FinBertSentiment(
                s.finbert_model_name, str(s.model_cache_dir), s.inference_device, local_only=not s.allow_model_downloads
            )
            log.info("Loaded FinBERT sentiment model %s", s.finbert_model_name)
            return _model
        except Exception as e:  # missing package, no weights, no network
            _load_error = f"{type(e).__name__}: {str(e)[:300]}"
            log.warning("FinBERT unavailable, using lexicon fallback: %s", _load_error)
    _model = LexiconSentiment()
    return _model


def sentiment_status() -> dict:
    m = get_sentiment_model()
    return {
        "name": m.name,
        "version": m.version,
        "is_fallback": m.is_fallback,
        "configured_backend": get_settings().sentiment_backend,
        "load_error": _load_error,
    }


def set_sentiment_model(model: SentimentModel | None) -> None:
    """Test hook."""
    global _model
    _model = model
