"""Alpaca stocks: real-time quotes (free IEX feed) and PAPER orders.

Per docs.alpaca.markets:
  market data  GET https://data.alpaca.markets/v2/stocks/quotes/latest?symbols=A,B&feed=iex
  paper orders POST https://paper-api.alpaca.markets/v2/orders
  auth headers APCA-API-KEY-ID and APCA-API-SECRET-KEY
Paper and live accounts have separate keys.

This client is hard-wired to the PAPER trading host. Live trading is a
separate, deliberate change after the week-12 gate, not a setting.
"""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import requests

PAPER_HOST = "https://paper-api.alpaca.markets"
DATA_HOST = "https://data.alpaca.markets"


@dataclass
class StockQuote:
    symbol: str
    bid: Optional[float]
    ask: Optional[float]
    bid_size: float
    ask_size: float
    quote_time: str
    ts: float = field(default_factory=time.time)

    @property
    def mid(self) -> Optional[float]:
        return None if self.bid is None or self.ask is None else (self.bid + self.ask) / 2

    @property
    def spread(self) -> Optional[float]:
        return None if self.bid is None or self.ask is None else self.ask - self.bid


def parse_quotes(payload: dict) -> dict[str, StockQuote]:
    out = {}
    for sym, q in (payload.get("quotes") or {}).items():
        bp, ap = float(q.get("bp") or 0), float(q.get("ap") or 0)
        out[sym] = StockQuote(
            symbol=sym,
            bid=bp or None,  # 0 means no active bid
            ask=ap or None,
            bid_size=float(q.get("bs") or 0),
            ask_size=float(q.get("as") or 0),
            quote_time=q.get("t", ""),
        )
    return out


class AlpacaClient:
    def __init__(self, key_id: Optional[str] = None, secret: Optional[str] = None,
                 feed: Optional[str] = None, timeout: float = 10):
        self.key_id = key_id or os.getenv("ALPACA_KEY_ID", "")
        self.secret = secret or os.getenv("ALPACA_SECRET_KEY", "")
        self.feed = feed or os.getenv("ALPACA_FEED", "iex")  # iex is the free real-time feed
        self.timeout = timeout
        self.http = requests.Session()

    @property
    def configured(self) -> bool:
        return bool(self.key_id and self.secret)

    def _headers(self) -> dict:
        if not self.configured:
            raise RuntimeError("Set ALPACA_KEY_ID and ALPACA_SECRET_KEY in .env (paper account keys).")
        return {"APCA-API-KEY-ID": self.key_id, "APCA-API-SECRET-KEY": self.secret}

    def _req(self, method: str, url: str, retries: int = 5, **kw) -> Any:
        for attempt in range(retries + 1):
            r = self.http.request(method, url, headers=self._headers(), timeout=self.timeout, **kw)
            if r.status_code == 429 and attempt < retries:
                time.sleep(min(2 ** attempt, 20))
                continue
            r.raise_for_status()
            return r.json()

    # ---- market data -----------------------------------------------------------
    def latest_quotes(self, symbols: list[str]) -> dict[str, StockQuote]:
        data = self._req("GET", f"{DATA_HOST}/v2/stocks/quotes/latest",
                         params={"symbols": ",".join(symbols), "feed": self.feed})
        return parse_quotes(data)

    # ---- paper account -----------------------------------------------------------
    def account(self) -> dict:
        return self._req("GET", f"{PAPER_HOST}/v2/account")

    def positions(self) -> list:
        return self._req("GET", f"{PAPER_HOST}/v2/positions")

    def place_limit_order(self, symbol: str, qty: int, side: str, limit_price: float,
                          time_in_force: str = "day") -> dict:
        if side not in ("buy", "sell") or qty < 1:
            raise ValueError("side must be buy or sell and qty at least 1")
        body = {
            "symbol": symbol, "qty": str(int(qty)), "side": side, "type": "limit",
            "limit_price": f"{limit_price:.2f}", "time_in_force": time_in_force,
            "client_order_id": f"qt-{uuid.uuid4()}",
        }
        return self._req("POST", f"{PAPER_HOST}/v2/orders", json=body)
