"""Polymarket US public market data (no key needed).

Host and paths per docs.polymarket.us:
  GET https://gateway.polymarket.us/v1/markets
  GET https://gateway.polymarket.us/v1/markets/{slug}/book
Book entries look like {"px": {"value": "0.55", "currency": "USD"}, "qty": "100"}.

ASSUMPTION TO VERIFY ON FIRST LIVE RUN: the docs don't state units. We treat
px.value as dollars (0 to 1) for the YES/long side and convert from cents if
a value above 1 shows up. Print one raw book (`python -m qt raw-book poly
<slug>`) and confirm before trusting signals.
"""
from __future__ import annotations

import time
from typing import Any, Iterator, Optional

import requests

from qt.config import settings
from qt.models import TopOfBook


class PolymarketUSClient:
    def __init__(self, gateway: Optional[str] = None, timeout: float = 10):
        self.gateway = (gateway or settings.polymarket_us_gateway).rstrip("/")
        self.timeout = timeout
        self.http = requests.Session()

    def get(self, path: str, params: Optional[dict] = None, retries: int = 5) -> Any:
        for attempt in range(retries + 1):
            r = self.http.get(self.gateway + path, params=params, timeout=self.timeout)
            if r.status_code == 429 and attempt < retries:
                wait = float(r.headers.get("Retry-After", 0) or 0) or min(2 ** attempt, 20)
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()

    def iter_open_markets(self, limit: int = 100, max_pages: int = 50) -> Iterator[dict]:
        for page in range(max_pages):
            data = self.get(
                "/v1/markets",
                {"active": "true", "closed": "false", "limit": limit, "offset": page * limit},
            )
            markets = data.get("markets", [])
            yield from markets
            if len(markets) < limit:
                break

    def book(self, slug: str) -> dict:
        return self.get(f"/v1/markets/{slug}/book")

    def top_of_book(self, slug: str) -> TopOfBook:
        return parse_book(slug, self.book(slug))


def _price(entry: dict) -> float:
    px = entry.get("px")
    value = float(px["value"] if isinstance(px, dict) else px)
    return value / 100 if value > 1 else value


def parse_book(slug: str, payload: dict) -> TopOfBook:
    data = payload.get("marketData", payload)
    bids = [(_price(e), float(e.get("qty", 0))) for e in data.get("bids") or []]
    offers = [(_price(e), float(e.get("qty", 0))) for e in data.get("offers") or []]
    best_bid = max(bids, default=None, key=lambda lv: lv[0])
    best_ask = min(offers, default=None, key=lambda lv: lv[0])
    return TopOfBook(
        venue="polymarket_us",
        market=slug,
        yes_bid=best_bid[0] if best_bid else None,
        yes_bid_size=best_bid[1] if best_bid else 0.0,
        yes_ask=best_ask[0] if best_ask else None,
        yes_ask_size=best_ask[1] if best_ask else 0.0,
    )
