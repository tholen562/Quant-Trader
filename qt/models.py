"""Shared data shapes. Prices are dollars per contract (0 to 1)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class TopOfBook:
    """Best prices for the YES side of a binary contract on one venue."""

    venue: str
    market: str  # Kalshi ticker or Polymarket US slug
    yes_bid: Optional[float]
    yes_ask: Optional[float]
    yes_bid_size: float = 0.0
    yes_ask_size: float = 0.0
    ts: float = field(default_factory=time.time)

    @property
    def no_ask(self) -> Optional[float]:
        """Buying NO costs 1 minus the best YES bid."""
        return None if self.yes_bid is None else round(1 - self.yes_bid, 4)

    @property
    def no_ask_size(self) -> float:
        return self.yes_bid_size

    def age(self, now: Optional[float] = None) -> float:
        return (now or time.time()) - self.ts


@dataclass
class Signal:
    pair_name: str
    action: str  # e.g. "BUY YES kalshi:X + BUY NO polymarket_us:Y"
    legs: list  # [(venue, market, side, price)]
    edge_per_contract: float  # dollars, after fees
    max_contracts: float
    ts: float = field(default_factory=time.time)
