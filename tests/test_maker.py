from qt.arb import Pair
from qt.maker import MakerSim, best_quote, is_filled, maker_fee
from qt.models import TopOfBook
from qt.risk import RiskManager
from qt.store import Store

PAIR = Pair("g", "K", "p", "grp")


def books(k_bid, k_ask, p_bid, p_ask):
    return {"K": TopOfBook("kalshi", "K", k_bid, k_ask, 100, 100),
            "p": TopOfBook("polymarket_us", "p", p_bid, p_ask, 100, 100)}


def test_kalshi_maker_fee_is_quarter_of_taker():
    assert maker_fee("kalshi", 100, 0.50) == 0.44   # vs 1.75 taker
    assert maker_fee("polymarket_us", 100, 0.50) == 0.0


def test_quote_found_when_resting_beats_taking():
    # Taking both sides costs 1.00 + fees (no arb). Resting a YES bid on Poly
    # one tick above its bid (0.481) and hedging NO on Kalshi at 0.49 does better.
    b = books(k_bid=0.51, k_ask=0.52, p_bid=0.48, p_ask=0.52)
    q = best_quote(PAIR, b, contracts=20, min_edge=0.005)
    assert q is not None
    assert (q.rest_venue, q.rest_side, q.hedge_venue, q.hedge_side) == ("polymarket_us", "yes", "kalshi", "no")
    assert q.price == 0.481


def test_no_quote_when_no_room():
    b = books(k_bid=0.49, k_ask=0.50, p_bid=0.49, p_ask=0.50)
    assert best_quote(PAIR, b, contracts=20, min_edge=0.02) is None


class FakeSim(MakerSim):
    """Evidence comes from test data instead of the venues."""
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.shares, self.last_px, self.trades = 1000.0, 0.50, []

    def poly_stats(self, q):
        return self.shares, self.last_px

    def kalshi_trades(self, q):
        return self.trades


def _sim():
    store, logs = Store(":memory:"), []
    sim = FakeSim(store, RiskManager(equity=1000), min_edge=0.005, log=logs.append, poly=object())
    return sim, store, logs


def test_touch_alone_does_not_fill():
    sim, store, _ = _sim()
    sim.step([PAIR], books(0.51, 0.52, 0.48, 0.52))
    q = sim.resting["g"]
    q.last_check -= 60
    # price touches our bid but no new volume traded: no fill under the strict model
    sim.step([PAIR], books(0.51, 0.52, 0.47, 0.48))
    assert store.db.execute("select count(*) from paper_fills").fetchone()[0] == 0


def test_volume_through_our_price_fills_and_hedges():
    sim, store, logs = _sim()
    sim.step([PAIR], books(0.51, 0.52, 0.48, 0.52))
    q = sim.resting["g"]
    assert q.price == 0.481 and q.last_shares == 1000.0
    q.last_check -= 60
    sim.shares, sim.last_px = 1012.0, 0.48   # 12 shares traded, last at 0.48 <= our 0.481
    sim.step([PAIR], books(0.51, 0.52, 0.47, 0.48))
    fills = store.db.execute("select venue, side, price, contracts from paper_fills order by venue").fetchall()
    assert fills == [("kalshi", "no", 0.49, 12.0), ("polymarket_us", "yes", 0.481, 12.0)]
    assert sim.resting["g"].filled == 12 and "MAKER FILL" in logs[0]


def test_volume_at_higher_price_does_not_fill():
    sim, store, _ = _sim()
    sim.step([PAIR], books(0.51, 0.52, 0.48, 0.52))
    sim.resting["g"].last_check -= 60
    sim.shares, sim.last_px = 1500.0, 0.50   # lots of volume, but above our bid
    sim.step([PAIR], books(0.51, 0.52, 0.48, 0.52))
    assert store.db.execute("select count(*) from paper_fills").fetchone()[0] == 0


def test_kalshi_tape_counts_only_sellers_through_our_price_after_placement():
    import datetime as dt
    from qt.maker import Quote, kalshi_fill_qty
    t0 = 1_800_000_000.0
    iso = lambda s: dt.datetime.fromtimestamp(t0 + s, dt.timezone.utc).isoformat()  # noqa: E731
    q = Quote("g", "kalshi", "K", "yes", 0.45, "polymarket_us", "p", "no", 20, "grp", t0)
    trades = [
        {"created_time": iso(1), "taker_outcome_side": "no", "yes_price_dollars": "0.44", "count_fp": "5"},   # before live
        {"created_time": iso(5), "taker_outcome_side": "no", "yes_price_dollars": "0.45", "count_fp": "7"},   # counts
        {"created_time": iso(6), "taker_outcome_side": "yes", "yes_price_dollars": "0.45", "count_fp": "9"},  # buyer, not us
        {"created_time": iso(7), "taker_outcome_side": "no", "yes_price_dollars": "0.46", "count_fp": "4"},   # above our bid
    ]
    assert kalshi_fill_qty(q, trades) == 7


def test_quote_keeps_its_place_while_still_good():
    sim, _, _ = _sim()
    sim.step([PAIR], books(0.51, 0.52, 0.48, 0.52))
    q = sim.resting["g"]
    sim.step([PAIR], books(0.51, 0.52, 0.479, 0.52))  # small wiggle
    assert sim.resting["g"] is q
