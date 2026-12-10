"""Settle paper fills once markets resolve, so logged edge can be compared
with realized P&L (the week-12 gate: realized edge >= half of paper edge).

Kalshi: GET /markets/{ticker} -> market.result is "yes" or "no" once settled.
Polymarket US: the book's stats.settlementPx (1 or 0 for the YES side).
Both are read defensively; a market without a clear result stays open.
"""
from __future__ import annotations

import time
from typing import Optional

from qt.store import Store


def kalshi_result(client, ticker: str) -> Optional[float]:
    m = client.get(f"/markets/{ticker}").get("market", {})
    result = (m.get("result") or "").lower()
    return {"yes": 1.0, "no": 0.0}.get(result)


def polymarket_us_result(client, slug: str) -> Optional[float]:
    data = client.book(slug).get("marketData", {})
    state = data.get("state", "")
    px = (data.get("stats") or {}).get("settlementPx")
    if not px or state not in ("MARKET_STATE_EXPIRED", "MARKET_STATE_TERMINATED"):
        return None
    value = float(px["value"] if isinstance(px, dict) else px)
    value = value / 100 if value > 1 else value
    return value if value in (0.0, 1.0) else None


def fill_pnl(side: str, price: float, contracts: float, fee: float, result_yes: float) -> float:
    payout = contracts * (result_yes if side == "yes" else 1 - result_yes)
    return round(payout - price * contracts - fee, 4)


def settle_open(store: Store, resolvers: dict) -> int:
    """resolvers: venue -> function(market) returning 1.0, 0.0 or None."""
    open_markets = store.db.execute(
        "SELECT DISTINCT venue, market FROM paper_fills "
        "WHERE (venue, market) NOT IN (SELECT venue, market FROM settlements)"
    ).fetchall()
    settled = 0
    for venue, market in open_markets:
        try:
            result = resolvers[venue](market)
        except Exception as e:  # noqa: BLE001
            print(f"[{venue}:{market}] could not check result: {e}")
            continue
        if result is None:
            continue
        store.db.execute(
            "INSERT INTO settlements VALUES (?,?,?,?)", (time.time(), venue, market, result)
        )
        settled += 1
    store.db.commit()
    return settled


def realized(store: Store) -> list[dict]:
    rows = store.db.execute(
        "SELECT f.ts, f.pair, f.venue, f.market, f.side, f.price, f.contracts, f.fee, "
        "f.expected_edge, s.result_yes FROM paper_fills f "
        "JOIN settlements s ON s.venue = f.venue AND s.market = f.market ORDER BY f.ts"
    ).fetchall()
    out = []
    for ts, pair, venue, market, side, price, n, fee, exp, res in rows:
        out.append({
            "ts": ts, "pair": pair, "venue": venue, "market": market, "side": side,
            "expected": exp, "pnl": fill_pnl(side, price, n, fee, res),
        })
    return out
