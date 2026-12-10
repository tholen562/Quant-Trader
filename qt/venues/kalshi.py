"""Kalshi REST client: signed requests, market list, order book.

Auth (per docs.kalshi.com): headers KALSHI-ACCESS-KEY, KALSHI-ACCESS-TIMESTAMP
(ms) and KALSHI-ACCESS-SIGNATURE = base64(sign(timestamp + METHOD + path)),
where path excludes the query string. RSA keys sign with RSA-PSS/SHA-256
(salt = digest length); Ed25519 keys sign the string directly.

This module only READS data. Order placement is deliberately not built yet:
it comes after paper trading passes its gate (week 9 in the plan).
"""
from __future__ import annotations

import base64
import time
from typing import Any, Iterator, Optional

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from qt.config import settings
from qt.models import TopOfBook

API_PREFIX = "/trade-api/v2"


class KalshiClient:
    def __init__(
        self,
        host: Optional[str] = None,
        key_id: Optional[str] = None,
        private_key_path: Optional[str] = None,
        timeout: float = 10,
    ):
        self.host = host or settings.kalshi_host
        self.key_id = key_id if key_id is not None else settings.kalshi_key_id
        path = private_key_path if private_key_path is not None else settings.kalshi_private_key_path
        self._key = self._load_key(path) if path else None
        self.timeout = timeout
        self.http = requests.Session()

    @staticmethod
    def _load_key(path: str):
        with open(path, "rb") as f:
            return serialization.load_pem_private_key(f.read(), password=None)

    def _sign(self, text: str) -> str:
        data = text.encode("utf-8")
        if isinstance(self._key, Ed25519PrivateKey):
            sig = self._key.sign(data)
        else:
            sig = self._key.sign(
                data,
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
                hashes.SHA256(),
            )
        return base64.b64encode(sig).decode("utf-8")

    def _headers(self, method: str, path: str) -> dict:
        if not (self._key and self.key_id):
            return {}  # public endpoints work without auth
        ts = str(int(time.time() * 1000))
        return {
            "KALSHI-ACCESS-KEY": self.key_id,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "KALSHI-ACCESS-SIGNATURE": self._sign(ts + method.upper() + path.split("?")[0]),
        }

    def get(self, endpoint: str, params: Optional[dict] = None, retries: int = 5) -> Any:
        path = API_PREFIX + endpoint
        for attempt in range(retries + 1):
            r = self.http.get(
                self.host + path, params=params, headers=self._headers("GET", path), timeout=self.timeout
            )
            if r.status_code == 429 and attempt < retries:
                # rate limited: back off, honoring Retry-After when given
                wait = float(r.headers.get("Retry-After", 0) or 0) or min(2 ** attempt, 20)
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()

    # ---- account (needs a key) -------------------------------------------
    def balance(self) -> Any:
        return self.get("/portfolio/balance")

    # ---- market data -----------------------------------------------------
    def iter_open_markets(
        self, limit: int = 1000, max_pages: int = 100, pause_s: float = 0.25
    ) -> Iterator[dict]:
        """Open markets, skipping multi-leg combo markets (mve_filter=exclude),
        which never have a twin on another venue."""
        cursor = None
        for page in range(max_pages):
            params = {"status": "open", "limit": limit, "mve_filter": "exclude"}
            if cursor:
                params["cursor"] = cursor
            if page:
                time.sleep(pause_s)  # stay under the public rate limit
            data = self.get("/markets", params)
            yield from data.get("markets", [])
            cursor = data.get("cursor")
            if not cursor:
                break

    def orderbook(self, ticker: str, depth: int = 10) -> dict:
        return self.get(f"/markets/{ticker}/orderbook", {"depth": depth})

    def top_of_book(self, ticker: str) -> TopOfBook:
        return parse_orderbook(ticker, self.orderbook(ticker))


def _levels(raw: Optional[list], cents: bool) -> list[tuple[float, float]]:
    out = []
    for price, qty in raw or []:
        p = float(price) / 100 if cents else float(price)
        out.append((p, float(qty)))
    return out


def parse_orderbook(ticker: str, payload: dict) -> TopOfBook:
    """Kalshi returns bids only, for both sides.

    A NO bid at X is a YES ask at 1 - X. Newer responses use
    orderbook_fp.yes_dollars / no_dollars (dollar strings); older ones use
    orderbook.yes / no in cents. Both are handled.
    """
    if "orderbook_fp" in payload:
        book = payload["orderbook_fp"] or {}
        yes = _levels(book.get("yes_dollars"), cents=False)
        no = _levels(book.get("no_dollars"), cents=False)
    else:
        book = payload.get("orderbook") or {}
        yes = _levels(book.get("yes"), cents=True)
        no = _levels(book.get("no"), cents=True)

    best_yes = max(yes, default=None, key=lambda lv: lv[0])
    best_no = max(no, default=None, key=lambda lv: lv[0])
    return TopOfBook(
        venue="kalshi",
        market=ticker,
        yes_bid=best_yes[0] if best_yes else None,
        yes_bid_size=best_yes[1] if best_yes else 0.0,
        yes_ask=round(1 - best_no[0], 4) if best_no else None,
        yes_ask_size=best_no[1] if best_no else 0.0,
    )
