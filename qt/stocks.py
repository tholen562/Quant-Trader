"""Stock side: record quotes, and place paper orders only through the risk layer.

No stock strategy is switched on yet. This is the plumbing (data in, risk-
checked paper orders out) that a strategy plugs into in month 4 of the plan.
"""
from __future__ import annotations

import time

from qt.risk import Decision, RiskManager
from qt.store import Store
from qt.venues.alpaca import AlpacaClient, StockQuote

STOCK_SCHEMA = """
CREATE TABLE IF NOT EXISTS stock_quotes (
    ts REAL NOT NULL, symbol TEXT NOT NULL, bid REAL, ask REAL,
    bid_size REAL, ask_size REAL, quote_time TEXT
);
CREATE INDEX IF NOT EXISTS ix_stock_quotes ON stock_quotes (symbol, ts);
"""


def save_quotes(store: Store, quotes: dict[str, StockQuote]) -> None:
    store.db.executescript(STOCK_SCHEMA)
    store.db.executemany(
        "INSERT INTO stock_quotes VALUES (?,?,?,?,?,?,?)",
        [(q.ts, q.symbol, q.bid, q.ask, q.bid_size, q.ask_size, q.quote_time) for q in quotes.values()],
    )
    store.db.commit()


def risk_checked_buy(client: AlpacaClient, risk: RiskManager, quote: StockQuote,
                     wanted_shares: int, event_group: str = "stocks") -> Decision:
    """Size a paper buy with the same risk rules as everything else.

    For a stock, the full price is treated as at risk per share. That is
    conservative, and fine at a $1,000 account size.
    """
    if quote.ask is None:
        return Decision(False, reason="no ask price")
    decision = risk.check(quote.ask, wanted_shares, event_group, data_age_s=time.time() - quote.ts)
    if decision.ok:
        client.place_limit_order(quote.symbol, int(decision.contracts), "buy", quote.ask)
        risk.record(event_group, quote.ask * decision.contracts)
    return decision
