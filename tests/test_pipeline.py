import time

from qt.dashboard import build
from qt.pairfinder import find_candidates, similarity
from qt.settle import fill_pnl, realized, settle_open
from qt.store import Store


def test_pairfinder_matches_same_event_and_rejects_different_month():
    kalshi = [("KXFED-26JAN", "Will the Fed cut rates in January 2027?"),
              ("KXFED-26MAR", "Will the Fed cut rates in March 2027?")]
    poly = [("fed-cut-jan-2027", "Fed rate cut in January 2027?")]
    found = find_candidates(kalshi, poly, min_score=0.3)
    assert [f[1] for f in found] == ["KXFED-26JAN"]  # March is excluded by the date rule


def test_similarity_unrelated_is_low():
    assert similarity("Fed cuts rates in January", "Lakers win the NBA title") < 0.2


def test_arb_pair_pnl_equals_locked_edge():
    # YES at 0.40 and NO at 0.45 on 100 contracts: one leg pays $100 either way
    for result in (1.0, 0.0):
        pnl = fill_pnl("yes", 0.40, 100, 1.68, result) + fill_pnl("no", 0.45, 100, 1.74, result)
        assert round(pnl, 2) == 11.58


def test_settle_and_dashboard_end_to_end(tmp_path):
    store = Store(":memory:")
    now = time.time()
    store.save_fill(now, "p", "kalshi", "K", "yes", 0.40, 100, 1.68, 5.79)
    store.save_fill(now, "p", "polymarket_us", "s", "no", 0.45, 100, 1.74, 5.79)
    n = settle_open(store, {"kalshi": lambda m: 1.0, "polymarket_us": lambda m: 1.0})
    assert n == 2
    assert settle_open(store, {"kalshi": lambda m: 1.0, "polymarket_us": lambda m: 1.0}) == 0
    assert round(sum(r["pnl"] for r in realized(store)), 2) == 11.58
    out = build(store, str(tmp_path / "dash.html"))
    page = open(out).read()
    assert "passes" in page and "$11.58" in page


def test_pairfinder_requires_outcome_name():
    kalshi = [("KXOSCARPIC-27-FJO", "Will Fjord win Best Picture at the Oscars? Fjord"),
              ("KXOSCARPIC-27-POS", "Will Possible Love win Best Picture at the Oscars? Possible Love")]
    poly = [("bestpic-fjord", "Oscar Winner: Best Picture Fjord", "Fjord")]
    found = find_candidates(kalshi, poly, min_score=0.3)
    assert [f[1] for f in found] == ["KXOSCARPIC-27-FJO"]


def test_pairfinder_rejects_same_name_different_bet():
    kalshi = [("KXDD-SGA", "Shai Gilgeous-Alexander: Double Double Shai Gilgeous-Alexander"),
              ("KXNBAMVP-SGA", "Who will win NBA MVP? Shai Gilgeous-Alexander")]
    poly = [("nba-mvp-sga", "NBA MVP Shai Gilgeous-Alexander", "Shai Gilgeous-Alexander")]
    found = find_candidates(kalshi, poly, min_score=0.4)
    assert [f[1] for f in found] == ["KXNBAMVP-SGA"]
