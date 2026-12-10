"""Command line entry point: python -m qt <command>

  check                         test both venues (and your Kalshi key, if set)
  markets kalshi|poly [--search WORDS]   list open markets, to build pairs.yaml
  raw-book kalshi|poly MARKET   print one raw order book (to verify units)
  run [--once]                  collect books, scan pairs, paper-trade signals
  summary                       counts and totals from the database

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
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
