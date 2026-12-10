"""Trading fee estimates, in dollars.

Kalshi's standard taker fee is round_up(0.07 x contracts x P x (1 - P)) to
the next cent, where P is the price in dollars. Resting (maker) orders pay
nothing on most markets; a few series charge a maker fee at 0.0175.
Some series use different multipliers, so check Kalshi's fee schedule page
for the markets you trade.

Polymarket US: its taker fee is reported to match Kalshi's at a 50c price.
We use the same formula as a starting assumption. Verify against their fee
schedule before trading real money and adjust POLYMARKET_US_TAKER_RATE.
"""
from __future__ import annotations

import math
import os

KALSHI_TAKER_RATE = 0.07
KALSHI_MAKER_RATE = 0.0175
POLYMARKET_US_TAKER_RATE = float(os.getenv("POLYMARKET_US_TAKER_RATE", "0.07"))


def _round_up_cents(x: float) -> float:
    # small epsilon guards against float noise like 1.7500000001
    return math.ceil(round(x * 100, 6)) / 100


def quadratic_fee(rate: float, contracts: float, price: float) -> float:
    if contracts <= 0:
        return 0.0
    if not 0 <= price <= 1:
        raise ValueError(f"price must be in dollars between 0 and 1, got {price}")
    return _round_up_cents(rate * contracts * price * (1 - price))


def taker_fee(venue: str, contracts: float, price: float) -> float:
    if venue == "kalshi":
        return quadratic_fee(KALSHI_TAKER_RATE, contracts, price)
    if venue == "polymarket_us":
        return quadratic_fee(POLYMARKET_US_TAKER_RATE, contracts, price)
    raise ValueError(f"unknown venue {venue}")


def fee_per_contract(venue: str, price: float, contracts: float = 100) -> float:
    """Average taker fee per contract at a given size (rounding spread out)."""
    return taker_fee(venue, contracts, price) / contracts
