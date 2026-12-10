"""Cross-venue arbitrage scanner.

If the same event trades on Kalshi and Polymarket US, buying YES on one venue
and NO on the other locks in $1 at settlement. When the two legs plus fees
cost less than $1, the difference is the edge.

Big caveat: the two contracts must settle on the SAME rule (same source,
same cutoff time). Pairs are matched by hand in pairs.yaml and should be
read side by side before they're trusted.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from qt.fees import taker_fee
from qt.models import Signal, TopOfBook


@dataclass(frozen=True)
class Pair:
    name: str
    kalshi_ticker: str
    polymarket_slug: str
    event_group: str  # for the per-event exposure cap
    title: str = ""   # readable name, e.g. "Iowa St. vs Iowa (Dec 10)"


def load_pairs(path: str = "pairs.yaml") -> list[Pair]:
    p = Path(path)
    if not p.exists():
        return []
    rows = yaml.safe_load(p.read_text()) or []
    return [
        Pair(
            name=r["name"],
            kalshi_ticker=r["kalshi_ticker"],
            polymarket_slug=r["polymarket_slug"],
            event_group=r.get("event_group", r["name"]),
            title=r.get("title", ""),
        )
        for r in rows
    ]


def _leg_cost(venue: str, price: float, contracts: float) -> float:
    return price * contracts + taker_fee(venue, contracts, price)


def check_direction(
    pair_name: str,
    yes_book: TopOfBook,
    no_book: TopOfBook,
    contracts: float,
    min_edge: float,
) -> Optional[Signal]:
    """Buy YES on yes_book's venue and NO on no_book's venue."""
    yes_px, no_px = yes_book.yes_ask, no_book.no_ask
    if yes_px is None or no_px is None:
        return None
    size = min(contracts, yes_book.yes_ask_size, no_book.no_ask_size)
    if size < 1:
        return None
    size = float(int(size))
    cost = _leg_cost(yes_book.venue, yes_px, size) + _leg_cost(no_book.venue, no_px, size)
    edge = round((size * 1.0 - cost) / size, 4)  # dollars per contract
    if edge < min_edge:
        return None
    return Signal(
        pair_name=pair_name,
        action=f"BUY YES {yes_book.venue}:{yes_book.market} + BUY NO {no_book.venue}:{no_book.market}",
        legs=[
            (yes_book.venue, yes_book.market, "yes", yes_px),
            (no_book.venue, no_book.market, "no", no_px),
        ],
        edge_per_contract=edge,
        max_contracts=size,
    )


def scan_pair(
    pair: Pair, kalshi: TopOfBook, poly: TopOfBook, contracts: float, min_edge: float
) -> Optional[Signal]:
    """Check both directions; return the better signal, if any."""
    candidates = [
        check_direction(pair.name, kalshi, poly, contracts, min_edge),
        check_direction(pair.name, poly, kalshi, contracts, min_edge),
    ]
    candidates = [c for c in candidates if c]
    return max(candidates, key=lambda s: s.edge_per_contract, default=None)
