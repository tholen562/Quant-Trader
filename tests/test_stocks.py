import time

from qt.risk import RiskManager
from qt.stocks import risk_checked_buy, save_quotes
from qt.store import Store
from qt.venues.alpaca import PAPER_HOST, AlpacaClient, StockQuote, parse_quotes


def test_parse_quotes_treats_zero_as_missing():
    q = parse_quotes({"quotes": {"AAPL": {"t": "x", "bp": 172.62, "bs": 2, "ap": 0, "as": 0}}})["AAPL"]
    assert q.bid == 172.62 and q.ask is None and q.mid is None


class FakeAlpaca(AlpacaClient):
    def __init__(self):
        super().__init__(key_id="k", secret="s")
        self.orders = []

    def place_limit_order(self, symbol, qty, side, limit_price, time_in_force="day"):
        self.orders.append((symbol, qty, side, limit_price))
        return {"id": "1", "status": "accepted"}


def test_stock_buy_is_sized_by_risk_layer():
    c, r = FakeAlpaca(), RiskManager(equity=1000)
    q = StockQuote("AAPL", 199.0, 200.0, 5, 5, "t")
    d = risk_checked_buy(c, r, q, wanted_shares=10)
    assert not d.ok and c.orders == []  # one share costs $200, over the $20 cap
    q2 = StockQuote("F", 9.9, 10.0, 100, 100, "t")
    d2 = risk_checked_buy(c, r, q2, wanted_shares=10)
    assert d2.ok and c.orders == [("F", 2, "buy", 10.0)]  # $20 / $10


def test_stale_quote_blocked():
    c, r = FakeAlpaca(), RiskManager(equity=1000)
    q = StockQuote("F", 9.9, 10.0, 100, 100, "t", ts=time.time() - 120)
    assert "stale" in risk_checked_buy(c, r, q, 1).reason


def test_client_is_paper_only_and_quotes_saved():
    assert PAPER_HOST == "https://paper-api.alpaca.markets"
    s = Store(":memory:")
    save_quotes(s, {"F": StockQuote("F", 9.9, 10.0, 100, 100, "t")})
    assert s.db.execute("select count(*) from stock_quotes").fetchone()[0] == 1
