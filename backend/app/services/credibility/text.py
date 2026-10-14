"""Text normalisation, content hashing and SimHash near-duplicate detection."""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata

_WS = re.compile(r"\s+")
_TAG = re.compile(r"<[^>]+>")
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    ["a", "an", "the", "of", "to", "in", "on", "for", "and", "or", "by", "with", "at", "from", "as", "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these", "those", "has", "have", "had", "will", "would", "can", "could", "may", "might", "said", "says", "say", "per"]
)


def strip_html(text: str) -> str:
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", text or ""))).strip()


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    return _WS.sub(" ", t).strip()


def content_hash(title: str, body: str) -> str:
    return hashlib.sha256(f"{normalize(title)}\n{normalize(body)}".encode()).hexdigest()


def tokens(text: str) -> list[str]:
    return [t for t in _WORD.findall(normalize(text)) if t not in _STOP and len(t) > 1]


def simhash(text: str, bits: int = 64) -> int:
    toks = tokens(text)
    shingles = [" ".join(toks[i: i + 3]) for i in range(max(1, len(toks) - 2))] or [""]
    v = [0] * bits
    for sh in shingles:
        h = int.from_bytes(hashlib.blake2b(sh.encode(), digest_size=8).digest(), "big")
        for b in range(bits):
            v[b] += 1 if (h >> b) & 1 else -1
    out = 0
    for b in range(bits):
        if v[b] > 0:
            out |= 1 << b
    return out


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def jaccard(a: str, b: str) -> float:
    sa, sb = set(tokens(a)), set(tokens(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def is_near_duplicate(sh_a: int, sh_b: int, text_a: str, text_b: str, max_hamming: int = 6, min_jaccard: float = 0.6) -> bool:
    return hamming(sh_a, sh_b) <= max_hamming or jaccard(text_a, text_b) >= min_jaccard
