"""SQLite storage. Simple to start; move to TimescaleDB when data grows."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from qt.models import Signal, TopOfBook

SCHEMA = """
CREATE TABLE IF NOT EXISTS book_snapshots (
    ts REAL NOT NULL, venue TEXT NOT NULL, market TEXT NOT NULL,
    yes_bid REAL, yes_ask REAL, yes_bid_size REAL, yes_ask_size REAL
);
CREATE INDEX IF NOT EXISTS ix_books ON book_snapshots (venue, market, ts);
CREATE TABLE IF NOT EXISTS signals (
    ts REAL NOT NULL, pair TEXT NOT NULL, action TEXT NOT NULL,
    legs TEXT NOT NULL, edge REAL NOT NULL, max_contracts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_fills (
    ts REAL NOT NULL, pair TEXT NOT NULL, venue TEXT NOT NULL, market TEXT NOT NULL,
    side TEXT NOT NULL, price REAL NOT NULL, contracts REAL NOT NULL, fee REAL NOT NULL,
    expected_edge REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settlements (
    ts REAL NOT NULL, venue TEXT NOT NULL, market TEXT NOT NULL, result_yes REAL NOT NULL,
    PRIMARY KEY (venue, market)
);
"""


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def save_book(self, b: TopOfBook) -> None:
        self.db.execute(
            "INSERT INTO book_snapshots VALUES (?,?,?,?,?,?,?)",
            (b.ts, b.venue, b.market, b.yes_bid, b.yes_ask, b.yes_bid_size, b.yes_ask_size),
        )
        self.db.commit()

    def save_signal(self, s: Signal) -> None:
        self.db.execute(
            "INSERT INTO signals VALUES (?,?,?,?,?,?)",
            (s.ts, s.pair_name, s.action, json.dumps(s.legs), s.edge_per_contract, s.max_contracts),
        )
        self.db.commit()

    def save_fill(self, ts, pair, venue, market, side, price, contracts, fee, expected_edge) -> None:
        self.db.execute(
            "INSERT INTO paper_fills VALUES (?,?,?,?,?,?,?,?,?)",
            (ts, pair, venue, market, side, price, contracts, fee, expected_edge),
        )
        self.db.commit()

    def summary(self) -> dict:
        q = lambda sql: self.db.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "book_snapshots": q("SELECT COUNT(*) FROM book_snapshots"),
            "signals": q("SELECT COUNT(*) FROM signals"),
            "paper_fills": q("SELECT COUNT(*) FROM paper_fills"),
            "paper_fees_paid": round(q("SELECT COALESCE(SUM(fee),0) FROM paper_fills"), 2),
            "expected_edge_logged": round(
                q("SELECT COALESCE(SUM(expected_edge),0) FROM paper_fills"), 2
            ),
        }
