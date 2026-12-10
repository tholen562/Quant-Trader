"""Risk layer. Every order passes through here; the bot cannot skip it.

Rules (defaults from the plan doc, all set in .env):
- per trade: risk at most 2% of equity
- per event group: at most 10% of equity across correlated positions
- daily stop: pause after a 5% loss in one day
- kill switch: stop everything after a 20% drawdown from the peak
- stale data: refuse to act on prices older than QT_MAX_DATA_AGE_S
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from qt.config import settings


@dataclass
class Decision:
    ok: bool
    contracts: float = 0.0
    reason: str = ""


@dataclass
class RiskManager:
    equity: float = settings.starting_cash
    max_risk_per_trade: float = settings.max_risk_per_trade
    max_per_event: float = settings.max_per_event
    daily_stop: float = settings.daily_stop
    kill_drawdown: float = settings.kill_drawdown
    max_data_age_s: float = settings.max_data_age_s

    peak_equity: float = field(init=False)
    day_start_equity: float = field(init=False)
    day: dt.date = field(init=False)
    exposure_by_event: dict = field(default_factory=lambda: defaultdict(float))
    killed: bool = False

    def __post_init__(self):
        self.peak_equity = self.equity
        self.day_start_equity = self.equity
        self.day = dt.date.today()

    # ---- state updates ----------------------------------------------------
    def mark(self, equity: float, today: Optional[dt.date] = None) -> None:
        today = today or dt.date.today()
        if today != self.day:
            self.day, self.day_start_equity = today, equity
        self.equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        if self.drawdown() >= self.kill_drawdown:
            self.killed = True

    def drawdown(self) -> float:
        return 0.0 if self.peak_equity <= 0 else 1 - self.equity / self.peak_equity

    def day_loss(self) -> float:
        return 0.0 if self.day_start_equity <= 0 else 1 - self.equity / self.day_start_equity

    # ---- the check every order goes through -------------------------------
    def check(
        self,
        cost_per_contract: float,
        wanted_contracts: float,
        event_group: str,
        data_age_s: float,
    ) -> Decision:
        if self.killed:
            return Decision(False, reason=f"kill switch: drawdown {self.drawdown():.0%}")
        if self.day_loss() >= self.daily_stop:
            return Decision(False, reason=f"daily stop: down {self.day_loss():.1%} today")
        if data_age_s > self.max_data_age_s:
            return Decision(False, reason=f"stale data: {data_age_s:.1f}s old")
        if cost_per_contract <= 0:
            return Decision(False, reason="bad price")

        # A binary contract can lose everything paid for it, so cost = risk.
        trade_cap = self.equity * self.max_risk_per_trade
        event_room = self.equity * self.max_per_event - self.exposure_by_event[event_group]
        budget = min(trade_cap, event_room)
        contracts = float(int(min(wanted_contracts, budget / cost_per_contract)))
        if contracts < 1:
            return Decision(False, reason="size cap: no room under per-trade or per-event limit")
        return Decision(True, contracts=contracts)

    def record(self, event_group: str, cost: float) -> None:
        self.exposure_by_event[event_group] += cost
