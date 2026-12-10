"""Settings, read from environment variables (see .env.example).

Keys never live in code or in git. On the server they go in a .env file
that only the bot's user can read.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader so we don't need an extra dependency."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

KALSHI_HOSTS = {
    "demo": "https://external-api.demo.kalshi.co",
    "prod": "https://external-api.kalshi.com",
}


@dataclass(frozen=True)
class Settings:
    # Kalshi
    kalshi_env: str = os.getenv("KALSHI_ENV", "demo")  # demo | prod
    kalshi_key_id: str = os.getenv("KALSHI_KEY_ID", "")
    kalshi_private_key_path: str = os.getenv("KALSHI_PRIVATE_KEY_PATH", "")

    # Polymarket US public market data needs no key
    polymarket_us_gateway: str = os.getenv(
        "POLYMARKET_US_GATEWAY", "https://gateway.polymarket.us"
    )

    # Storage
    db_path: str = os.getenv("QT_DB_PATH", "data/qt.sqlite3")

    # Paper account and risk rules (see the plan doc)
    starting_cash: float = float(os.getenv("QT_STARTING_CASH", "1000"))
    max_risk_per_trade: float = float(os.getenv("QT_MAX_RISK_PER_TRADE", "0.02"))
    max_per_event: float = float(os.getenv("QT_MAX_PER_EVENT", "0.10"))
    daily_stop: float = float(os.getenv("QT_DAILY_STOP", "0.05"))
    kill_drawdown: float = float(os.getenv("QT_KILL_DRAWDOWN", "0.20"))
    max_data_age_s: float = float(os.getenv("QT_MAX_DATA_AGE_S", "10"))

    # Minimum edge after fees, in dollars per contract, before we act
    min_edge: float = float(os.getenv("QT_MIN_EDGE", "0.01"))

    poll_seconds: float = float(os.getenv("QT_POLL_SECONDS", "5"))

    @property
    def kalshi_host(self) -> str:
        if self.kalshi_env not in KALSHI_HOSTS:
            raise ValueError(f"KALSHI_ENV must be demo or prod, got {self.kalshi_env!r}")
        return KALSHI_HOSTS[self.kalshi_env]


settings = Settings()
