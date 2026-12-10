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

Fill model (strict): a paper order only fills on evidence of real trading
at or through its price AFTER it was placed (plus a latency allowance):
- Kalshi: the public trade tape (GET /markets/trades) with the taker's side.
  A resting YES bid at p fills from trades where a taker SOLD yes (taker
  positioned NO) at a YES price <= p; size = contracts traded.
- Polymarket US: no public tape, so the book's cumulative sharesTraded and
  lastTradePx are compared between checks. Volume counts only if the last
  trade crossed our price. Trades in between are not seen, so this misses
  some fills (conservative).
Partial fills are hedged as they happen. The hedge is taken at the ask seen
on the next scan (a few seconds of adverse movement included); size beyond
what the book shows is charged one tick worse.
An order keeps its place while it still clears half the minimum edge, so
its queue position isn't thrown away every time prices wiggle.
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
    filled: float = 0.0
    last_shares: Optional[float] = None  # Polymarket cumulative volume at last check
    last_check: float = 0.0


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


LATENCY_S = 2.0          # an order isn't live until ~2s after we decide to place it
POLY_CHECK_EVERY_S = 15  # Polymarket evidence needs a book request; pace it


def is_filled(q: Quote, rest_book: TopOfBook) -> bool:
    """Loose test (kept for comparison only): the side's ask touched our price."""
    a = ask(rest_book, q.rest_side)
    return a is not None and a <= q.price


def kalshi_fill_qty(q: Quote, trades: list[dict]) -> float:
    """Contracts that traded through our resting Kalshi bid after it went live."""
    live_from = q.placed + LATENCY_S
    qty = 0.0
    for t in trades:
        ts = t.get("created_time", "")
        try:
            import datetime as dt
            when = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if when < live_from:
            continue
        taker = t.get("taker_outcome_side") or t.get("taker_side")
        if q.rest_side == "yes":  # we bid YES: a taker selling YES (positioned NO) at <= our price
            px = float(t.get("yes_price_dollars") or 0)
            if taker == "no" and px <= q.price:
                qty += float(t.get("count_fp") or t.get("count") or 0)
        else:                     # we bid NO: a taker selling NO (positioned YES) at <= our price
            px = float(t.get("no_price_dollars") or 0)
            if taker == "yes" and px <= q.price:
                qty += float(t.get("count_fp") or t.get("count") or 0)
    return qty


def poly_fill_qty(q: Quote, prev_shares: Optional[float], shares: float, last_px: Optional[float]) -> float:
    """Volume since the last check that we can credit to our resting order.
    Only counted if the most recent trade crossed our price."""
    if prev_shares is None or last_px is None or shares <= prev_shares:
        return 0.0
    crossed = last_px <= q.price if q.rest_side == "yes" else last_px >= round(1 - q.price, 4)
    return shares - prev_shares if crossed else 0.0


def _amount(x) -> Optional[float]:
    if x is None:
        return None
    return float(x["value"] if isinstance(x, dict) else x)


class MakerSim:
    def __init__(self, store, risk, min_edge: float, log=print, kalshi=None, poly=None):
        self.store, self.risk, self.min_edge, self.log = store, risk, min_edge, log
        self.kalshi, self.poly = kalshi, poly
        self.resting: dict[str, Quote] = {}
        self.fills = 0

    # ---- evidence from each venue (overridable in tests) --------------------
    def kalshi_trades(self, q: Quote) -> list[dict]:
        data = self.kalshi.get("/markets/trades", {"ticker": q.rest_market, "min_ts": int(q.last_check or q.placed), "limit": 1000})
        return data.get("trades", [])

    def poly_stats(self, q: Quote) -> tuple[float, Optional[float]]:
        stats = (self.poly.book(q.rest_market).get("marketData") or {}).get("stats") or {}
        return float(stats.get("sharesTraded") or 0), _amount(stats.get("lastTradePx"))

    def evidence(self, q: Quote, now: float) -> float:
        if q.rest_venue == "kalshi":
            if now - q.placed < LATENCY_S:
                return 0.0
            qty = kalshi_fill_qty(q, self.kalshi_trades(q))
            q.last_check = now
            return qty
        if now - q.last_check < POLY_CHECK_EVERY_S:
            return 0.0
        shares, last_px = self.poly_stats(q)
        qty = poly_fill_qty(q, q.last_shares, shares, last_px)
        q.last_shares, q.last_check = shares, now
        return qty

    # ---- main loop step ---------------------------------------------------------
    def step(self, pairs: list[Pair], books: dict) -> None:
        now = time.time()
        for pair in pairs:
            q = self.resting.get(pair.name)
            if q:
                try:
                    qty = min(self.evidence(q, now), q.contracts - q.filled)
                except Exception as e:  # noqa: BLE001
                    self.log(f"[{q.pair}] evidence check failed: {e}")
                    qty = 0
                if qty >= 1:
                    hedge_book = books.get(q.hedge_market)
                    self._fill(q, float(int(qty)), hedge_book)
                    q.filled += float(int(qty))
                    if q.filled >= q.contracts:
                        del self.resting[pair.name]
                        continue
                if self._still_good(q, books):
                    continue  # keep our place in line
                del self.resting[pair.name]
            size = self._size(pair)
            new = best_quote(pair, books, size, self.min_edge) if size else None
            if new:
                if new.rest_venue == "polymarket_us" and self.poly is not None:
                    try:
                        new.last_shares, _ = self.poly_stats(new)  # volume baseline
                    except Exception:  # noqa: BLE001
                        new.last_shares = None
                    new.last_check = now
                self.resting[pair.name] = new

    def _still_good(self, q: Quote, books: dict) -> bool:
        rest_book, hedge_book = books.get(q.rest_market), books.get(q.hedge_market)
        if not rest_book or not hedge_book:
            return False
        h, a = ask(hedge_book, q.hedge_side), ask(rest_book, q.rest_side)
        if h is None or a is None:
            return False
        n = max(q.contracts - q.filled, 1)
        edge = (1 - q.price - h - taker_fee(q.hedge_venue, n, h) / n
                - maker_fee(q.rest_venue, n, q.price) / n)
        return edge >= self.min_edge / 2

    def _size(self, pair: Pair) -> float:
        # Worst case for a hedged pair is about $1 per contract; size so that is within limits.
        d = self.risk.check(1.0, 10_000, pair.event_group, data_age_s=0)
        return d.contracts if d.ok else 0

    def _hedge_price(self, q: Quote, n: float, hedge_book: Optional[TopOfBook]) -> Optional[float]:
        if hedge_book is None:
            return None
        h = ask(hedge_book, q.hedge_side)
        if h is None:
            return None
        if q.hedge_venue == "polymarket_us" and self.poly is not None:
            try:
                hedge_book = self.poly.top_of_book(q.hedge_market)  # real size
                h = ask(hedge_book, q.hedge_side)
            except Exception:  # noqa: BLE001
                pass
        size = hedge_book.yes_ask_size if q.hedge_side == "yes" else hedge_book.no_ask_size
        if size and size < n:  # the rest costs one tick more
            tick = TICK[q.hedge_venue]
            h = (h * size + (h + tick) * (n - size)) / n
        return h

    def _fill(self, q: Quote, n: float, hedge_book: Optional[TopOfBook]) -> None:
        h = self._hedge_price(q, n, hedge_book)
        if h is None:
            self.log(f"[{q.pair}] maker fill x{n:.0f} but no hedge price: logged unhedged")
            return
        now = time.time()
        rest_fee = maker_fee(q.rest_venue, n, q.price)
        hedge_fee = taker_fee(q.hedge_venue, n, h)
        edge_total = n * (1 - q.price - h) - rest_fee - hedge_fee
        name = f"{q.pair}:maker"
        self.store.save_fill(now, name, q.rest_venue, q.rest_market, q.rest_side, q.price, n, rest_fee, edge_total / 2)
        self.store.save_fill(now, name, q.hedge_venue, q.hedge_market, q.hedge_side, round(h, 4), n, hedge_fee, edge_total / 2)
        self.risk.record(q.event_group, (q.price + h) * n)
        self.fills += 1
        self.log(f"[{q.pair}] MAKER FILL {q.rest_side.upper()} {q.rest_venue} @{q.price:.3f} + hedge "
                 f"{q.hedge_side.upper()} {q.hedge_venue} @{h:.3f} x{n:.0f} = ${edge_total:+.2f}")

    def summary(self) -> str:
        return f"{len(self.resting)} resting paper quotes, {self.fills} maker fills this run"
