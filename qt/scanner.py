"""Fast scan: batched prices for every pair in a few requests.

Kalshi  GET /markets?tickers=A,B,...  -> yes_bid/ask_dollars and sizes
PolyUS  GET /v1/markets?slug=a&slug=b -> bestBidQuote / bestAskQuote (no sizes)

Polymarket's batch has no sizes, so any pair that looks close to an arb is
re-checked with its full order book before a signal is logged.
"""
from __future__ import annotations

import time
from typing import Iterable

from qt.arb import Pair, scan_pair
from qt.models import TopOfBook

CHUNK = 100


def _chunks(items: list, n: int = CHUNK) -> Iterable[list]:
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _f(x):
    return None if x in (None, "", "0", "0.0000") else float(x)


def kalshi_tops(client, tickers: list[str]) -> dict[str, TopOfBook]:
    out = {}
    for chunk in _chunks(tickers):
        for m in client.get("/markets", {"tickers": ",".join(chunk)}).get("markets", []):
            out[m["ticker"]] = TopOfBook(
                venue="kalshi", market=m["ticker"],
                yes_bid=_f(m.get("yes_bid_dollars")), yes_ask=_f(m.get("yes_ask_dollars")),
                yes_bid_size=float(m.get("yes_bid_size_fp") or 0),
                yes_ask_size=float(m.get("yes_ask_size_fp") or 0),
            )
    return out


def _quote(q):
    if not q:
        return None
    return _f(q.get("value") if isinstance(q, dict) else q)


def poly_tops(client, slugs: list[str]) -> dict[str, TopOfBook]:
    out = {}
    for chunk in _chunks(slugs):
        data = client.get("/v1/markets", [("slug", s) for s in chunk] + [("limit", len(chunk))])
        for m in data.get("markets", []):
            # sizes unknown from the batch: marked large here, confirmed from the book later
            out[m["slug"]] = TopOfBook(
                venue="polymarket_us", market=m["slug"],
                yes_bid=_quote(m.get("bestBidQuote")), yes_ask=_quote(m.get("bestAskQuote")),
                yes_bid_size=1e9, yes_ask_size=1e9,
            )
    return out


def fast_scan(pairs: list[Pair], kalshi, poly, min_edge: float, screen_slack: float = 0.0):
    """Returns (signals, books). A pair passes the screen if it would clear
    min_edge - screen_slack using batch prices; it is then confirmed with
    Polymarket's full book (real sizes)."""
    kt = kalshi_tops(kalshi, [p.kalshi_ticker for p in pairs])
    pt = poly_tops(poly, [p.polymarket_slug for p in pairs])
    signals, books = [], []
    for pair in pairs:
        kb, pb = kt.get(pair.kalshi_ticker), pt.get(pair.polymarket_slug)
        if not kb or not pb:
            continue
        books += [kb, pb]
        if not scan_pair(pair, kb, pb, contracts=10_000, min_edge=min_edge - screen_slack):
            continue
        time.sleep(0.2)
        full = poly.top_of_book(pair.polymarket_slug)  # real sizes
        sig = scan_pair(pair, kb, full, contracts=10_000, min_edge=min_edge)
        if sig:
            signals.append((pair, sig, kb, full))
    return signals, books
