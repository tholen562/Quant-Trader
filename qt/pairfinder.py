"""Suggest matching markets across Kalshi and Polymarket US.

Matching is by title similarity, with one hard rule: any numbers or dates in
the titles (a strike, a date, a rate) must agree, because "Fed cuts in March"
and "Fed cuts in June" read alike but are different bets.

Output is a list of CANDIDATES. A person still reads both contracts'
settlement rules before a pair goes into pairs.yaml.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

STOP = {
    "the", "a", "an", "will", "be", "of", "in", "on", "by", "to", "for", "at", "or",
    "and", "is", "than", "above", "below", "vs", "v", "who", "what", "which", "win", "wins",
}
MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9.%$]+", text.lower()) if t not in STOP]


def _anchors(text: str) -> set[str]:
    """Numbers and month names: must match for two markets to be the same."""
    out = set()
    for t in _tokens(text):
        t = t.strip(".")
        if re.fullmatch(r"[$]?\d+(\.\d+)?%?", t):
            out.add(t.strip("$"))
        elif t[:3] in MONTHS and t.isalpha():
            out.add(f"m{MONTHS[t[:3]]}")
    return out


def similarity(a: str, b: str) -> float:
    ta, tb = set(_tokens(a)), set(_tokens(b))
    if not ta or not tb:
        return 0.0
    jaccard = len(ta & tb) / len(ta | tb)
    ratio = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return round(0.6 * jaccard + 0.4 * ratio, 3)


def find_candidates(
    kalshi: list[tuple[str, str]],
    poly: list[tuple[str, str]],
    min_score: float = 0.45,
    top: int = 50,
) -> list[tuple[float, str, str, str, str]]:
    """kalshi/poly: lists of (id, title). Returns (score, k_id, k_title, p_id, p_title)."""
    poly_anchors = [(pid, pt, _anchors(pt)) for pid, pt in poly]
    out = []
    for kid, kt in kalshi:
        ka = _anchors(kt)
        for pid, pt, pa in poly_anchors:
            if ka != pa:
                continue  # different numbers or dates: not the same contract
            s = similarity(kt, pt)
            if s >= min_score:
                out.append((s, kid, kt, pid, pt))
    out.sort(reverse=True)
    return out[:top]
