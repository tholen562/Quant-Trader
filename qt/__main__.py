"""Command line entry point: python -m qt <command>

  check                         test both venues (and your Kalshi key, if set)
  markets kalshi|poly [--search WORDS]   list open markets, to build pairs.yaml
  raw-book kalshi|poly MARKET   print one raw order book (to verify units)
  run [--once]                  collect books, scan pairs, paper-trade signals
  summary                       counts and totals from the database
  find-pairs                    suggest matching markets across the two venues
  game-pairs                    auto-match game winners and write pairs.yaml
  scan                          one fast scan of all pairs (closest to an arb first)
  stocks [--symbols ..] [--once] real-time IEX quotes via Alpaca (paper keys)
  settle                        record results for resolved markets
  dashboard                     write data/dashboard.html (realized vs expected edge)

Paper trading only. Nothing here places a real order.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from qt.arb import load_pairs, scan_pair
from qt.config import settings
from qt.fees import taker_fee
from qt.risk import RiskManager
from qt.store import Store
from qt.venues.kalshi import KalshiClient
from qt.venues.polymarket_us import PolymarketUSClient


def cmd_check(_args) -> int:
    ok = True
    k = KalshiClient()
    try:
        first = next(k.iter_open_markets(limit=1, max_pages=1), None)
        print(f"Kalshi ({settings.kalshi_env}) market data: OK", f"- e.g. {first['ticker']}" if first else "")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"Kalshi market data: FAILED ({e})")
    if settings.kalshi_key_id and settings.kalshi_private_key_path:
        try:
            print("Kalshi key: OK, balance:", k.balance())
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"Kalshi key: FAILED ({e})")
    else:
        print("Kalshi key: not set (fine for market data; needed for account calls)")
    p = PolymarketUSClient()
    try:
        first = next(p.iter_open_markets(limit=1, max_pages=1), None)
        print("Polymarket US market data: OK", f"- e.g. {first.get('slug')}" if first else "")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"Polymarket US market data: FAILED ({e})")
    return 0 if ok else 1


def cmd_markets(args) -> int:
    words = (args.search or "").lower().split()
    if args.venue == "kalshi":
        rows = ((m.get("ticker"), m.get("title", "")) for m in KalshiClient().iter_open_markets())
    else:
        rows = (
            (m.get("slug"), m.get("question") or m.get("title", ""))
            for m in PolymarketUSClient().iter_open_markets()
        )
    shown = 0
    for key, title in rows:
        if all(w in f"{key} {title}".lower() for w in words):
            print(f"{key}\t{title}")
            shown += 1
            if shown >= args.limit:
                break
    return 0


def cmd_raw_book(args) -> int:
    if args.venue == "kalshi":
        raw = KalshiClient().orderbook(args.market)
    else:
        raw = PolymarketUSClient().book(args.market)
    print(json.dumps(raw, indent=2)[:4000])
    return 0


def run_once(store: Store, risk: RiskManager, kalshi: KalshiClient, poly: PolymarketUSClient) -> None:
    pairs = load_pairs()
    if not pairs:
        print("No pairs in pairs.yaml yet. Use `python -m qt markets` to find matching markets.")
        return
    for pair in pairs:
        try:
            kb = kalshi.top_of_book(pair.kalshi_ticker)
            pb = poly.top_of_book(pair.polymarket_slug)
        except Exception as e:  # noqa: BLE001
            print(f"[{pair.name}] data error: {e}")
            continue
        store.save_book(kb)
        store.save_book(pb)

        signal = scan_pair(pair, kb, pb, contracts=10_000, min_edge=settings.min_edge)
        if not signal:
            continue
        store.save_signal(signal)

        cost_per = sum(price for _, _, _, price in signal.legs)
        decision = risk.check(
            cost_per_contract=cost_per,
            wanted_contracts=signal.max_contracts,
            event_group=pair.event_group,
            data_age_s=max(kb.age(), pb.age()),
        )
        if not decision.ok:
            print(f"[{pair.name}] signal {signal.edge_per_contract:+.3f}/ct blocked: {decision.reason}")
            continue

        n = decision.contracts
        now = time.time()
        for venue, market, side, price in signal.legs:
            store.save_fill(now, pair.name, venue, market, side, price, n,
                            taker_fee(venue, n, price), signal.edge_per_contract * n / 2)
        risk.record(pair.event_group, cost_per * n)
        print(f"[{pair.name}] PAPER {signal.action} x{n:.0f} "
              f"edge {signal.edge_per_contract:+.3f}/ct = ${signal.edge_per_contract * n:.2f} expected")


def cmd_run(args) -> int:
    store, risk = Store(settings.db_path), RiskManager()
    kalshi, poly = KalshiClient(), PolymarketUSClient()
    print(f"Paper mode. Kalshi env: {settings.kalshi_env}. Polling every {settings.poll_seconds}s.")
    while True:
        run_once(store, risk, kalshi, poly)
        if args.once:
            return 0
        time.sleep(settings.poll_seconds)


def cmd_summary(_args) -> int:
    print(json.dumps(Store(settings.db_path).summary(), indent=2))
    return 0


def cmd_find_pairs(args) -> int:
    from qt.pairfinder import find_candidates

    k = [(m.get("ticker"), f"{m.get('title', '')} {m.get('yes_sub_title') or ''}".strip())
         for m in KalshiClient().iter_open_markets()]
    p = []
    for m in PolymarketUSClient().iter_open_markets():
        q, t = m.get("question") or "", m.get("title") or ""
        outcome = t if t and t.lower() not in q.lower() else ""
        p.append((m.get("slug"), f"{q} {outcome}".strip(), outcome))
    print(f"# {len(k)} Kalshi and {len(p)} Polymarket US open markets compared.")
    print("# CANDIDATES ONLY: read both settlement rules before copying into pairs.yaml.")
    for score, kid, kt, pid, pt in find_candidates(k, p, min_score=args.min_score, top=args.top):
        print(f"\n# score {score}\n#   Kalshi: {kt}\n#   Poly:   {pt}")
        print(f"- name: {pid}\n  kalshi_ticker: {kid}\n  polymarket_slug: {pid}\n  event_group: {pid}")
    return 0


def build_game_pairs(k, p, days: int = 2, out: str = "pairs.yaml", verbose: bool = False) -> int:
    """Match game-winner markets, drop pairs whose prices disagree, write pairs.yaml.
    Game markets settle on the same result (who won, overtime included) on both
    venues. Each pair is price-checked here and re-scanned every cycle."""
    import yaml

    from qt.games import kalshi_games, match_games, poly_games, sanity_check
    from qt.scanner import kalshi_tops, poly_tops

    pairs = match_games(poly_games(p, days=days), kalshi_games(k))
    kt = kalshi_tops(k, [x.kalshi_ticker for x in pairs])
    pt = poly_tops(p, [x.polymarket_slug for x in pairs])
    keep, dropped = [], []
    for pair in pairs:
        kb, pb = kt.get(pair.kalshi_ticker), pt.get(pair.polymarket_slug)
        ok, why = sanity_check(kb, pb) if kb and pb else (False, "no price data")
        (keep if ok else dropped).append((pair, why))
    rows = [{"name": pr.name, "title": pr.title, "kalshi_ticker": pr.kalshi_ticker,
             "polymarket_slug": pr.polymarket_slug, "event_group": pr.event_group} for pr, _ in keep]
    with open(out, "w") as f:
        f.write("# Generated by `python -m qt game-pairs`. Game winners only.\n")
        yaml.safe_dump(rows, f, sort_keys=False)
    if verbose:
        print(f"Matched {len(pairs)} games; kept {len(keep)}, dropped {len(dropped)}. Wrote {out}.")
        for pr, why in dropped[:15]:
            print(f"  dropped {pr.name}: {why}")
    return len(keep)


def cmd_game_pairs(args) -> int:
    build_game_pairs(KalshiClient(), PolymarketUSClient(), args.days, args.out, verbose=True)
    return 0


def cmd_scan(_args) -> int:
    """One fast scan of every pair (batched prices), printing the closest ones."""
    from qt.arb import load_pairs
    from qt.fees import fee_per_contract
    from qt.scanner import kalshi_tops, poly_tops

    pairs = load_pairs()
    k, p = KalshiClient(), PolymarketUSClient()
    t0 = time.time()
    kt = kalshi_tops(k, [x.kalshi_ticker for x in pairs])
    pt = poly_tops(p, [x.polymarket_slug for x in pairs])
    rows = []
    for pr in pairs:
        kb, pb = kt.get(pr.kalshi_ticker), pt.get(pr.polymarket_slug)
        if not kb or not pb or None in (kb.yes_ask, kb.yes_bid, pb.yes_ask, pb.yes_bid):
            continue
        costs = []
        for yes, no, yv, nv in [(kb.yes_ask, 1 - pb.yes_bid, "kalshi", "polymarket_us"),
                                (pb.yes_ask, 1 - kb.yes_bid, "polymarket_us", "kalshi")]:
            costs.append(yes + no + fee_per_contract(yv, yes) + fee_per_contract(nv, no))
        rows.append((min(costs), pr.name))
    rows.sort()
    print(f"Scanned {len(rows)} pairs in {time.time() - t0:.1f}s. Cost to lock in $1, fees included:")
    for c, n in rows[:10]:
        print(f"  ${c:.3f}  {n}")
    return 0


def cmd_stocks(args) -> int:
    from qt.stocks import save_quotes
    from qt.venues.alpaca import AlpacaClient

    c = AlpacaClient()
    if not c.configured:
        print("Alpaca keys not set. Add ALPACA_KEY_ID and ALPACA_SECRET_KEY (paper) to .env.")
        return 1
    acct = c.account()
    print(f"Alpaca paper account: status {acct.get('status')}, cash ${float(acct.get('cash', 0)):,.2f}")
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    store = Store(settings.db_path)
    while True:
        quotes = c.latest_quotes(symbols)
        save_quotes(store, quotes)
        for q in quotes.values():
            print(f"{q.symbol:6} bid {q.bid} x{q.bid_size:.0f}  ask {q.ask} x{q.ask_size:.0f}  ({q.quote_time})")
        if args.once:
            return 0
        time.sleep(settings.poll_seconds)


def cmd_settle(_args) -> int:
    from qt.settle import kalshi_result, polymarket_us_result, settle_open

    k, p = KalshiClient(), PolymarketUSClient()
    n = settle_open(Store(settings.db_path), {
        "kalshi": lambda m: kalshi_result(k, m),
        "polymarket_us": lambda m: polymarket_us_result(p, m),
    })
    print(f"Settled {n} market(s).")
    return 0


def cmd_dashboard(args) -> int:
    from qt.dashboard import build

    print("Wrote", build(Store(settings.db_path), args.out))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="qt")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    m = sub.add_parser("markets")
    m.add_argument("venue", choices=["kalshi", "poly"])
    m.add_argument("--search")
    m.add_argument("--limit", type=int, default=50)
    m.set_defaults(fn=cmd_markets)
    rb = sub.add_parser("raw-book")
    rb.add_argument("venue", choices=["kalshi", "poly"])
    rb.add_argument("market")
    rb.set_defaults(fn=cmd_raw_book)
    r = sub.add_parser("run")
    r.add_argument("--once", action="store_true")
    r.set_defaults(fn=cmd_run)
    sub.add_parser("summary").set_defaults(fn=cmd_summary)
    fp = sub.add_parser("find-pairs")
    fp.add_argument("--min-score", type=float, default=0.45)
    fp.add_argument("--top", type=int, default=30)
    fp.set_defaults(fn=cmd_find_pairs)
    gp = sub.add_parser("game-pairs")
    gp.add_argument("--days", type=int, default=2)
    gp.add_argument("--out", default="pairs.yaml")
    gp.set_defaults(fn=cmd_game_pairs)
    st = sub.add_parser("stocks")
    st.add_argument("--symbols", default="SPY,QQQ,AAPL,MSFT,NVDA")
    st.add_argument("--once", action="store_true")
    st.set_defaults(fn=cmd_stocks)
    sub.add_parser("scan").set_defaults(fn=cmd_scan)
    sub.add_parser("settle").set_defaults(fn=cmd_settle)
    d = sub.add_parser("dashboard")
    d.add_argument("--out", default="data/dashboard.html")
    d.set_defaults(fn=cmd_dashboard)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
