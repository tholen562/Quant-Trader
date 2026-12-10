"""Always-on runner for the Mac (started by launchd; see scripts/install-mac.sh).

Schedule:
  every QT_POLL_SECONDS  fast scan of all pairs; paper-trade signals via the risk layer
  every 6 hours          rebuild game pairs (new games appear daily)
  every hour             settle resolved markets, rebuild the dashboard
  every minute           stock quotes, if Alpaca paper keys are set

Paper trading only. Errors are logged and the loop carries on.
"""
from __future__ import annotations

import time
import traceback

from qt.arb import load_pairs
from qt.config import settings
from qt.fees import taker_fee
from qt.risk import RiskManager
from qt.scanner import fast_scan
from qt.store import Store
from qt.venues.kalshi import KalshiClient
from qt.venues.polymarket_us import PolymarketUSClient

PAIRS_EVERY = 6 * 3600
SETTLE_EVERY = 3600
STOCKS_EVERY = 5
STOCK_SYMBOLS = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA"]


def _alpaca_keys_from_env_file() -> dict:
    """Re-read .env so Alpaca keys added after start are picked up."""
    keys = {}
    try:
        for line in open(".env"):
            name, _, value = line.strip().partition("=")
            if name == "ALPACA_KEY_ID" and value:
                keys["key_id"] = value.strip().strip('"')
            if name == "ALPACA_SECRET_KEY" and value:
                keys["secret"] = value.strip().strip('"')
    except FileNotFoundError:
        pass
    return keys


def _code_stamp() -> float:
    """Newest modification time of the bot's code. When it changes (after a
    git pull), the daemon exits and launchd restarts it on the new code."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent
    return max(f.stat().st_mtime for f in root.rglob("*.py"))


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def _every(last: dict, key: str, seconds: float, now: float) -> bool:
    if now - last.get(key, 0) >= seconds:
        last[key] = now
        return True
    return False


def paper_trade(store, risk, pair, sig, kb, pb) -> None:
    store.save_signal(sig)
    cost_per = sum(price for _, _, _, price in sig.legs)
    d = risk.check(cost_per, sig.max_contracts, pair.event_group, max(kb.age(), pb.age()))
    if not d.ok:
        log(f"[{pair.name}] signal {sig.edge_per_contract:+.3f}/ct blocked: {d.reason}")
        return
    n, now = d.contracts, time.time()
    for venue, market, side, price in sig.legs:
        store.save_fill(now, pair.name, venue, market, side, price, n,
                        taker_fee(venue, n, price), sig.edge_per_contract * n / 2)
    risk.record(pair.event_group, cost_per * n)
    log(f"[{pair.name}] PAPER {sig.action} x{n:.0f} edge {sig.edge_per_contract:+.3f}/ct "
        f"= ${sig.edge_per_contract * n:.2f} expected")


def main() -> None:
    from qt.__main__ import build_game_pairs  # shared with the CLI
    from qt.dashboard import build as build_dashboard
    from qt.settle import kalshi_result, polymarket_us_result, settle_open

    from qt.alerts import Alerter, gap_alerts
    from qt.maker import MakerSim

    store, risk = Store(settings.db_path), RiskManager()
    kalshi, poly = KalshiClient(), PolymarketUSClient()
    maker = MakerSim(store, RiskManager(), settings.min_edge, log=log, kalshi=kalshi, poly=poly)
    alerter = Alerter(log=log)
    last: dict = {}
    stamp = _code_stamp()
    log(f"daemon started (paper mode, Kalshi {settings.kalshi_env})")
    while True:
        now = time.time()
        if _code_stamp() != stamp:
            log("code updated: restarting on the new version")
            raise SystemExit(0)  # launchd KeepAlive starts it again
        try:
            if _every(last, "pairs", PAIRS_EVERY, now):
                kept = build_game_pairs(kalshi, poly, days=2, out="pairs.yaml")
                log(f"game pairs rebuilt: {kept} kept")
            pairs = load_pairs()
            signals, books = fast_scan(pairs, kalshi, poly, settings.min_edge)
            for b in books:
                store.save_book(b)
            for pair, sig, kb, pb in signals:
                paper_trade(store, risk, pair, sig, kb, pb)
                alerter.notify(f"arb:{pair.name}", "Paper arb found",
                               f"{pair.title or pair.name}: {sig.action}, edge {sig.edge_per_contract * 100:.1f}c/contract. "
                               f"Check DraftKings.")
            by_market = {b.market: b for b in books}
            fills_before = maker.fills
            maker.step(pairs, by_market)
            if maker.fills > fills_before:
                alerter.notify("maker", "Paper limit order filled",
                               f"{maker.fills - fills_before} new paper fill(s). Details in the daily report.")
            gap_alerts(alerter, pairs, by_market)
            if _every(last, "settle", SETTLE_EVERY, now):
                n = settle_open(store, {
                    "kalshi": lambda m: kalshi_result(kalshi, m),
                    "polymarket_us": lambda m: polymarket_us_result(poly, m),
                })
                build_dashboard(store, "data/dashboard.html")
                log(f"settled {n} market(s); dashboard updated; {maker.summary()}; {store.summary()}")
            if _every(last, "stocks", STOCKS_EVERY, now):
                from qt.venues.alpaca import AlpacaClient
                c = AlpacaClient(**_alpaca_keys_from_env_file())
                if c.configured:
                    from qt.stocks import save_quotes
                    save_quotes(store, c.latest_quotes(STOCK_SYMBOLS))
        except Exception:  # noqa: BLE001
            log("error, continuing:\n" + traceback.format_exc(limit=3))
            time.sleep(30)
        time.sleep(settings.poll_seconds)


if __name__ == "__main__":
    main()
