import datetime as dt

from qt.arb import Pair, scan_pair
from qt.fees import taker_fee
from qt.models import TopOfBook
from qt.risk import RiskManager
from qt.venues.kalshi import parse_orderbook
from qt.venues.polymarket_us import parse_book


def test_kalshi_fee_matches_published_examples():
    # 100 contracts at 50c -> $1.75; at 30c -> $1.47; at 10c -> $0.63
    assert taker_fee("kalshi", 100, 0.50) == 1.75
    assert taker_fee("kalshi", 100, 0.30) == 1.47
    assert taker_fee("kalshi", 100, 0.10) == 0.63
    assert taker_fee("kalshi", 1, 0.50) == 0.02  # rounds up to the next cent


def test_parse_kalshi_dollar_book():
    payload = {"orderbook_fp": {"yes_dollars": [["0.4500", "100"], ["0.4400", "50"]],
                                "no_dollars": [["0.5200", "80"]]}}
    b = parse_orderbook("TICK", payload)
    assert b.yes_bid == 0.45 and b.yes_bid_size == 100
    assert b.yes_ask == 0.48 and b.yes_ask_size == 80  # 1 - 0.52


def test_parse_kalshi_legacy_cents_book():
    b = parse_orderbook("TICK", {"orderbook": {"yes": [[45, 10]], "no": [[52, 5]]}})
    assert b.yes_bid == 0.45 and b.yes_ask == 0.48


def test_parse_polymarket_us_book():
    payload = {"marketData": {
        "bids": [{"px": {"value": "0.40", "currency": "USD"}, "qty": "30"},
                 {"px": {"value": "0.41", "currency": "USD"}, "qty": "10"}],
        "offers": [{"px": {"value": "0.44", "currency": "USD"}, "qty": "25"}]}}
    b = parse_book("slug", payload)
    assert b.yes_bid == 0.41 and b.yes_ask == 0.44 and b.yes_ask_size == 25


PAIR = Pair("test", "K", "p", "grp")


def test_arb_found_when_cheap_enough():
    # YES on Kalshi at 0.40 + NO on Poly at (1 - 0.55) = 0.45 -> 0.85 before fees
    k = TopOfBook("kalshi", "K", yes_bid=0.38, yes_ask=0.40, yes_bid_size=100, yes_ask_size=100)
    p = TopOfBook("polymarket_us", "p", yes_bid=0.55, yes_ask=0.57, yes_bid_size=100, yes_ask_size=100)
    s = scan_pair(PAIR, k, p, contracts=100, min_edge=0.01)
    assert s is not None
    assert s.legs[0][:3] == ("kalshi", "K", "yes")
    assert 0.10 < s.edge_per_contract < 0.15  # 0.15 gross minus about 3.4c of fees


def test_no_arb_when_prices_agree():
    k = TopOfBook("kalshi", "K", yes_bid=0.49, yes_ask=0.51, yes_bid_size=100, yes_ask_size=100)
    p = TopOfBook("polymarket_us", "p", yes_bid=0.49, yes_ask=0.51, yes_bid_size=100, yes_ask_size=100)
    assert scan_pair(PAIR, k, p, contracts=100, min_edge=0.0) is None


def test_risk_caps_size_at_two_percent():
    r = RiskManager(equity=1000)
    d = r.check(cost_per_contract=0.50, wanted_contracts=1000, event_group="g", data_age_s=1)
    assert d.ok and d.contracts == 40  # $20 / $0.50


def test_risk_per_event_cap():
    r = RiskManager(equity=1000)
    r.record("g", 95)  # $95 already on this event; cap is $100
    d = r.check(cost_per_contract=1.0, wanted_contracts=100, event_group="g", data_age_s=1)
    assert d.ok and d.contracts == 5


def test_risk_blocks_stale_data_daily_stop_and_kill():
    r = RiskManager(equity=1000)
    assert not r.check(0.5, 10, "g", data_age_s=60).ok
    r.mark(940, today=r.day)  # -6% today
    assert "daily stop" in r.check(0.5, 10, "g", 1).reason
    r.mark(790, today=r.day + dt.timedelta(days=1))  # new day, but -21% from peak
    assert r.killed and "kill switch" in r.check(0.5, 10, "g", 1).reason
