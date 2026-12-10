"""Alerts: tell Ben when a game is worth checking on DraftKings Predictions.

Flow: the bot watches Kalshi and Polymarket US; when they disagree on a game
by QT_ALERT_GAP or more (default 4 cents), or a paper trade fires, it sends
an alert with both prices and a link to DraftKings Predictions. Ben checks
DraftKings himself and decides. Nothing here trades anywhere.

Delivery:
- Mac notification (always, when running on macOS).
- Phone push through ntfy (free app, https://ntfy.sh) if NTFY_TOPIC is set
  in .env. Tapping the push opens DraftKings Predictions. The topic name works
  like a password: anyone who knows it can read the alerts, so keep it long
  and random.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from typing import Optional

import requests

DK_URL = "https://predictions.draftkings.com"
GAP = float(os.getenv("QT_ALERT_GAP", "0.04"))
QUIET_S = 30 * 60  # at most one alert per game per 30 minutes


def _env_value(name: str) -> str:
    """Read from .env each time, so a topic added later works without a restart."""
    try:
        for line in open(".env"):
            k, _, v = line.strip().partition("=")
            if k == name:
                return v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return os.getenv(name, "")


class Alerter:
    def __init__(self, log=print, send_mac: Optional[bool] = None, http=None):
        self.log = log
        self.send_mac = shutil.which("osascript") is not None if send_mac is None else send_mac
        self.http = http or requests.Session()
        self.last_sent: dict[str, float] = {}
        self.sent = 0

    def _due(self, key: str, now: float) -> bool:
        last = self.last_sent.get(key)
        if last is not None and now - last < QUIET_S:
            return False
        self.last_sent[key] = now
        return True

    def notify(self, key: str, title: str, message: str, now: Optional[float] = None) -> bool:
        now = now or time.time()
        if not self._due(key, now):
            return False
        self.sent += 1
        self.log(f"ALERT {title}: {message}")
        if self.send_mac:
            safe = lambda s: s.replace("\\", "").replace('"', "'")  # noqa: E731
            subprocess.run(["osascript", "-e",
                            f'display notification "{safe(message)}" with title "{safe(title)}" sound name "Glass"'],
                           check=False, timeout=10)
        topic = _env_value("NTFY_TOPIC")
        if topic:
            try:
                self.http.post(f"https://ntfy.sh/{topic}", data=message.encode("utf-8"), timeout=10,
                               headers={"Title": title, "Click": DK_URL, "Tags": "chart_with_upwards_trend",
                                        "Actions": f"view, Open DraftKings, {DK_URL}"})
            except Exception as e:  # noqa: BLE001
                self.log(f"phone alert failed: {e}")
        return True


def _mid(book) -> Optional[float]:
    if book is None or book.yes_bid is None or book.yes_ask is None:
        return None
    return (book.yes_bid + book.yes_ask) / 2


def gap_alerts(alerter: Alerter, pairs, books: dict, gap: float = GAP, now: Optional[float] = None) -> int:
    """Alert on games where Kalshi and Polymarket US disagree by `gap` or more."""
    n = 0
    for p in pairs:
        km, pm = _mid(books.get(p.kalshi_ticker)), _mid(books.get(p.polymarket_slug))
        if km is None or pm is None or abs(km - pm) < gap:
            continue
        team = (p.title.split(" vs ")[0] if p.title else p.name)
        cheaper = "Kalshi" if km < pm else "Polymarket"
        msg = (f"{p.title or p.name}: {team} to win is {km * 100:.0f}c on Kalshi vs "
               f"{pm * 100:.0f}c on Polymarket ({abs(km - pm) * 100:.0f}c apart, {cheaper} cheaper). "
               f"Check DraftKings.")
        if alerter.notify(f"gap:{p.name}", "Price gap: check DraftKings", msg, now):
            n += 1
    return n
