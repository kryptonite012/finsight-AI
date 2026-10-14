"""Rule-based financial claim extraction: claim type, polarity, quantities (normalised) and dates.

Quantities are normalised to a base currency unit where possible:
  * INR amounts in crore/lakh/million/billion -> INR crore
  * USD amounts -> USD million
  * percentages kept as percent
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

CLAIM_PATTERNS: dict[str, re.Pattern[str]] = {
    "contract_order": re.compile(r"\b(contract|order|tender|bags?|bagged|secures?|secured|awarded|wins?|won)\b", re.I),
    "acquisition": re.compile(r"\b(acquir\w+|merger|takeover|buy(?:s|ing)? stake|stake sale)\b", re.I),
    "earnings": re.compile(r"\b(profit|revenue|earnings|ebitda|results|quarter|q[1-4]|net income|margin)\b", re.I),
    "dividend_buyback": re.compile(r"\b(dividend|buyback|bonus issue|split)\b", re.I),
    "regulatory": re.compile(r"\b(sebi|rbi|regulator|probe|investigation|penalty|order against|raid|ban|show cause)\b", re.I),
    "guidance": re.compile(r"\b(guidance|target|forecast|expects?|outlook|projects?)\b", re.I),
    "management": re.compile(r"\b(ceo|cfo|chairman|resign\w*|appoint\w*|md)\b", re.I),
    "rating": re.compile(r"\b(upgrade\w*|downgrade\w*|rating|target price)\b", re.I),
}

_NEG_POLARITY = re.compile(r"\b(loses?|lost|cancel\w*|den(y|ies|ied)|miss\w*|decline\w*|fall\w*|probe|penalty|fraud|raid|ban\w*|resign\w*|cut\w*|downgrade\w*|loss)\b", re.I)
_POS_POLARITY = re.compile(r"\b(wins?|won|secures?|bag\w*|beat\w*|rise\w*|jump\w*|surge\w*|record|upgrade\w*|approv\w*|awarded|profit)\b", re.I)

_AMOUNT = re.compile(
    r"(?P<cur>₹|rs\.?|inr|\$|usd|us\$)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>crore|cr|lakh|lakhs|million|mn|billion|bn|k)?\b"
    r"|(?P<num2>\d[\d,]*(?:\.\d+)?)\s*(?P<unit2>crore|cr|lakh|lakhs|million|mn|billion|bn)\s*(?P<cur2>rupees|dollars|usd|inr)?",
    re.I,
)
_PCT = re.compile(r"(?P<num>-?\d+(?:\.\d+)?)\s?(%|per ?cent|percent)", re.I)
_DATE_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_DATE_TEXT = re.compile(
    r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s+(20\d{2})\b", re.I
)
_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Quantity:
    value: float
    unit: str  # INR_crore | USD_million | percent
    raw: str

    def as_dict(self) -> dict:
        return {"value": self.value, "unit": self.unit, "raw": self.raw}


@dataclass
class Claim:
    text: str
    claim_type: str
    polarity: str
    quantities: list[Quantity] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _normalize_amount(num: float, unit: str | None, cur: str | None) -> Quantity | None:
    unit = (unit or "").lower()
    cur = (cur or "").lower()
    is_usd = cur in ("$", "usd", "us$", "dollars")
    if is_usd:
        mult = {"million": 1, "mn": 1, "billion": 1000, "bn": 1000, "k": 0.001, "": 1e-6}.get(unit, 1e-6)
        return Quantity(round(num * mult, 6), "USD_million", "")
    # default to INR
    mult = {"crore": 1, "cr": 1, "lakh": 0.01, "lakhs": 0.01, "million": 0.1, "mn": 0.1, "billion": 100, "bn": 100,
            "k": 1e-4, "": 1e-7}.get(unit, 1e-7)
    if not unit and not cur:
        return None
    return Quantity(round(num * mult, 6), "INR_crore", "")


def extract_quantities(text: str) -> list[Quantity]:
    out: list[Quantity] = []
    for m in _AMOUNT.finditer(text):
        if m.group("num"):
            q = _normalize_amount(_num(m.group("num")), m.group("unit"), m.group("cur"))
        else:
            q = _normalize_amount(_num(m.group("num2")), m.group("unit2"), m.group("cur2") or "inr")
        if q:
            q.raw = m.group(0).strip()
            out.append(q)
    for m in _PCT.finditer(text):
        out.append(Quantity(float(m.group("num")), "percent", m.group(0)))
    return out


def extract_dates(text: str) -> list[str]:
    found: list[str] = []
    for m in _DATE_ISO.finditer(text):
        try:
            found.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat())
        except ValueError:
            continue
    for m in _DATE_TEXT.finditer(text):
        try:
            found.append(date(int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1))).isoformat())
        except (ValueError, KeyError):
            continue
    return sorted(set(found))


def classify_sentence(s: str) -> str | None:
    best, best_hits = None, 0
    for name, pat in CLAIM_PATTERNS.items():
        hits = len(pat.findall(s))
        if hits > best_hits:
            best, best_hits = name, hits
    return best


def polarity_of(s: str) -> str:
    neg = len(_NEG_POLARITY.findall(s))
    pos = len(_POS_POLARITY.findall(s))
    if pos > neg:
        return "positive"
    if neg > pos:
        return "negative"
    return "neutral"


def extract_claims(title: str, body: str, max_claims: int = 5) -> list[Claim]:
    sentences = [title.strip()] + [s.strip() for s in _SENT_SPLIT.split(body or "") if len(s.strip()) > 20]
    claims: list[Claim] = []
    seen: set[str] = set()
    for s in sentences:
        ctype = classify_sentence(s)
        if not ctype:
            continue
        key = s.lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        kws = sorted({w.lower() for p in CLAIM_PATTERNS.values() for w in p.findall(s) if isinstance(w, str)})
        claims.append(Claim(s[:600], ctype, polarity_of(s), extract_quantities(s), extract_dates(s), kws[:10]))
        if len(claims) >= max_claims:
            break
    return claims
