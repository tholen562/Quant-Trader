"""Paper simulation of a resting-order (maker) arbitrage.

Idea: instead of paying the taker fee on both venues, rest a limit order on
one venue at a price that locks in an edge if it fills, then immediately
hedge by taking the other side on the other venue.

Fees (checked Dec 2026):
- Kalshi game series (KXNBAGAME etc.) are "quadratic_with_maker_fees":
  maker fee = round_up(0.0175 x C x P x (1-P)), a quarter of the taker fee.
- Polymarket US is reported to charge no fee on resting orders
  (POLYMARKET_US_MAKER_RATE, default 0; verify before real money).
So resting on Polymarket and hedging on Kalshi is usually cheapest; the
code prices both choices and picks the better one per pair.

Fill model (deliberately simple, and optimistic about queue position):
a resting buy at price p is treated as filled when a later snapshot shows
the opposite side's best price crossing it (someone sold through our bid).
Fills are logged as paper trades with the hedge priced at that moment, so
the realized edge includes any slippage on the hedge.
"""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from typing import Optional

from qt.arb import Pair
from qt.fees import quadratic_fee, taker_fee
from qt.models import TopOfBook

KALSHI_MAKER_RATE = 0.0175
POLYMARKET_US_MAKER_RATE = float(os.getenv("POLYMARKET_US_MAKER_RATE", "0"))
TICK = {"kalshi": 0.01, "polymarket_us": 0.001}


def maker_fee(venue: str, contracts: float, price: float) -> float:
    rate = KALSHI_MAKER_RATE if venue == "kalshi" else POLYMARKET_US_MAKER_RATE
    return quadratic_fee(rate, contracts, price) if rate else 0.0


def ask(book: TopOfBook, side: str) -> Optional[float]:
    return book.yes_ask if side == "yes" else book.no_ask


def bid(book: TopOfBook, side: str) -> Optional[float]:
    """Best bid for a side. A NO bid is 1 - the YES ask."""
    if side == "yes":
        return book.yes_bid
    return None if book.yes_ask is None else round(1 - book.yes_ask, 4)


@dataclass
class Quote:
    pair: str
    rest_venue: str
    rest_market: str
    rest_side: str  # yes | no
    price: float
    hedge_venue: str
    hedge_market: str
    hedge_side: str
    contracts: float
    event_group: str
    placed: float


def best_quote(pair: Pair, books: dict, contracts: float, min_edge: float) -> Optional[Quote]:
    """Highest-edge resting order across the 4 choices (venue x side)."""
    best, best_edge = None, -1.0
    legs = {"kalshi": (pair.kalshi_ticker, books.get(pair.kalshi_ticker)),
            "polymarket_us": (pair.polymarket_slug, books.get(pair.polymarket_slug))}
    for rest_venue, hedge_venue in (("polymarket_us", "kalshi"), ("kalshi", "polymarket_us")):
        rest_mkt, rest_book = legs[rest_venue]
        hedge_mkt, hedge_book = legs[hedge_venue]
        if not rest_book or not hedge_book:
            continue
        for rest_side in ("yes", "no"):
            hedge_side = "no" if rest_side == "yes" else "yes"
            h = ask(hedge_book, hedge_side)
            b, a = bid(rest_book, rest_side), ask(rest_book, rest_side)
            if h is None or b is None or a is None:
                continue
            tick = TICK[rest_venue]
            # Highest price we can pay and still clear min_edge after both fees.
            hedge_cost = h + taker_fee(hedge_venue, contracts, h) / contracts
            p = 1 - hedge_cost - min_edge
            p = math.floor(round(p / tick, 6)) * tick
            p -= maker_fee(rest_venue, contracts, max(min(p, 0.99), 0.01)) / contracts
            p = math.floor(round(p / tick, 6)) * tick
            # Must improve the book (be first in line) and not cross it.
            p = min(p, round(b + tick, 4))
            if p <= b or p >= a or p <= 0:
                continue
            edge = 1 - p - hedge_cost - maker_fee(rest_venue, contracts, p) / contracts
            if edge >= min_edge and edge > best_edge:
                best_edge = edge
                best = Quote(pair.name, rest_venue, rest_mkt, rest_side, round(p, 4),
                             hedge_venue, hedge_mkt, hedge_side, contracts, pair.event_group, time.time())
    return best


def is_filled(q: Quote, rest_book: TopOfBook) -> bool:
    """Someone sold through our bid: the side's best ask is now at or below it."""
    a = ask(rest_book, q.rest_side)
    return a is not None and a <= q.price


class MakerSim:
    def __init__(self, store, risk, min_edge: float, log=print):
        self.store, self.risk, self.min_edge, self.log = store, risk, min_edge, log
        self.resting: dict[str, Quote] = {}

    def step(self, pairs: list[Pair], books: dict) -> None:
        for pair in pairs:
            q = self.resting.get(pair.name)
            if q:
                rest_book = books.get(q.rest_market)
                hedge_book = books.get(q.hedge_market)
                if rest_book and hedge_book and is_filled(q, rest_book):
                    self._fill(q, hedge_book)
                    del self.resting[pair.name]
                    continue
            # (re)quote: cancel and replace whenever the best price moves
            size = self._size(pair)
            new = best_quote(pair, books, size, self.min_edge) if size else None
            if new:
                self.resting[pair.name] = new
            else:
                self.resting.pop(pair.name, None)

    def _size(self, pair: Pair) -> float:
        # Worst case for a hedged pair is about $1 per contract; size so that is within limits.
        d = self.risk.check(1.0, 10_000, pair.event_group, data_age_s=0)
        return d.contracts if d.ok else 0

    def _fill(self, q: Quote, hedge_book: TopOfBook) -> None:
        h = ask(hedge_book, q.hedge_side)
        if h is None:
            self.log(f"[{q.pair}] maker fill but no hedge price: left unhedged in paper log")
            return
        n, now = q.contracts, time.time()
        rest_fee = maker_fee(q.rest_venue, n, q.price)
        hedge_fee = taker_fee(q.hedge_venue, n, h)
        edge_total = n * (1 - q.price - h) - rest_fee - hedge_fee
        name = f"{q.pair}:maker"
        self.store.save_fill(now, name, q.rest_venue, q.rest_market, q.rest_side, q.price, n, rest_fee, edge_total / 2)
        self.store.save_fill(now, name, q.hedge_venue, q.hedge_market, q.hedge_side, h, n, hedge_fee, edge_total / 2)
        self.risk.record(q.event_group, (q.price + h) * n)
        self.log(f"[{q.pair}] MAKER FILL {q.rest_side.upper()} {q.rest_venue} @{q.price:.3f} + hedge "
                 f"{q.hedge_side.upper()} {q.hedge_venue} @{h:.3f} x{n:.0f} = ${edge_total:+.2f}")

    def summary(self) -> str:
        return f"{len(self.resting)} resting paper quotes"
