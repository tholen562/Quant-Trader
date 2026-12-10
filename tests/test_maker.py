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


def test_fill_and_hedge_logged():
    store, logs = Store(":memory:"), []
    sim = MakerSim(store, RiskManager(equity=1000), min_edge=0.005, log=logs.append)
    sim.step([PAIR], books(0.51, 0.52, 0.48, 0.52))
    q = sim.resting["g"]
    assert not is_filled(q, books(0.51, 0.52, 0.48, 0.52)["p"])
    # a seller hits our 0.481 bid: Poly's ask drops to 0.48
    sim.step([PAIR], books(0.51, 0.52, 0.47, 0.48))
    assert "g" not in sim.resting or sim.resting["g"] is not q
    fills = store.db.execute("select venue, side, price from paper_fills order by venue").fetchall()
    assert fills == [("kalshi", "no", 0.49), ("polymarket_us", "yes", 0.481)]
    assert "MAKER FILL" in logs[0]
