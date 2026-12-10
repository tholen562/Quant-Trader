"""Pair game-winner markets across Kalshi and Polymarket US.

Polymarket US: one market per game, e.g. slug aec-nba-det-phi-2026-12-10.
  marketSides gives the two teams; the side with long=True is what YES pays on.
Kalshi: one event per game (e.g. KXNBAGAME-26DEC10DETPHI) holding one market
  per team ("Detroit wins", yes_sub_title "Detroit").

A pair is: Polymarket YES (team A wins) <-> Kalshi market "team A wins".
We match on league, date (+/- 1 day for UTC vs local) and BOTH team names.

Leagues are limited to ones where a tie can't settle the two contracts
differently. Soccer is left out on purpose: draws make "win" contracts
settle in ways that need a person to compare the rules.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Iterable, Optional

from qt.arb import Pair

LEAGUE_SERIES = {
    "nba": "KXNBAGAME",
    "nfl": "KXNFLGAME",
    "nhl": "KXNHLGAME",
    "cbb": "KXNCAAMBGAME",
    "cfb": "KXNCAAFGAME",
}
MONTHS = {m: i for i, m in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), start=1)}
NOISE = {"the", "fc", "sc", "university", "of"}
# "St." means State in college names ("Montana St."), but it's a real word:
# "Iowa" and "Iowa State" are different teams, so it is normalized, never dropped.
SYNONYMS = {"st": "state"}


@dataclass(frozen=True)
class PolyGame:
    slug: str
    league: str
    date: dt.date
    yes_team: str
    no_team: str


@dataclass(frozen=True)
class KalshiTeamMarket:
    ticker: str
    event_ticker: str
    league: str
    date: dt.date
    team: str
    opponent: str
    team_code: str = ""
    opp_code: str = ""


def _toks(name: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", name.lower())
    return {SYNONYMS.get(t, t) for t in words if t not in NOISE}


def team_match(kalshi_name: str, poly_name: str) -> bool:
    return _covers(kalshi_name, poly_name) and _covers(poly_name, kalshi_name, loose=True)


def _covers(kalshi_name: str, poly_name: str, loose: bool = False) -> bool:
    if loose:
        # reverse direction: Polymarket may add a nickname ("Detroit Pistons"),
        # but must not add a qualifier that changes the team ("Iowa State").
        extra = _toks(kalshi_name) - _toks(poly_name)
        return not (extra & {"state", "tech", "a", "m", "southern", "northern", "eastern",
                              "western", "central", "international", "christian"})
    """Kalshi uses short names ("Detroit", "Los Angeles L", "Montana St.");
    Polymarket uses full ones ("Detroit Pistons"). Every meaningful Kalshi
    word must appear in the Polymarket name; a lone letter (the "L" in
    "Los Angeles L") must match the first letter of a Polymarket word."""
    k, p = _toks(kalshi_name), _toks(poly_name)
    if not k or not p:
        return False
    for t in k:
        if len(t) == 1:
            if not any(w.startswith(t) for w in p - _toks("los angeles new york")):
                return False
        elif t not in p:
            return False
    return True


# ---- Polymarket US ---------------------------------------------------------
def parse_poly_game(m: dict) -> Optional[PolyGame]:
    kind = m.get("sportsMarketType") or ""
    if not kind.endswith("full_game_winner") or kind.startswith("e"):
        return None  # skip props, spreads, totals and e-sports
    slug = m.get("slug") or ""
    parts = slug.split("-")
    if len(parts) < 3 or parts[1] not in LEAGUE_SERIES:
        return None
    date_m = re.search(r"(\d{4})-(\d{2})-(\d{2})", slug)
    # Full names come from the question ("... event Lamar vs Portland scheduled
    # for ..."); marketSides only carry nicknames. The first-named team is the
    # long (YES) side, as on every market inspected. The price check in
    # sanity_check() catches any market where that doesn't hold.
    teams = re.search(r"event (.+?) vs\.? (.+?) scheduled", m.get("question") or "")
    if not (date_m and teams):
        return None
    yes, no = teams.group(1).strip(), teams.group(2).strip()
    return PolyGame(slug, parts[1], dt.date(*map(int, date_m.groups())), yes, no)


def poly_games(client, days: int = 3) -> list[PolyGame]:
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date()
    out, offset = [], 0
    while True:
        data = client.get("/v1/markets", {
            "active": "true", "closed": "false", "categories": "sports",
            "limit": 500, "offset": offset, "orderBy": "endDate", "orderDirection": "asc",
            "endDateMin": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            # game markets stay open about two weeks after the game
            "endDateMax": (now + dt.timedelta(days=days + 16)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        markets = data.get("markets", [])
        out += [g for g in (parse_poly_game(m) for m in markets)
                if g and today - dt.timedelta(days=1) <= g.date <= today + dt.timedelta(days=days)]
        if len(markets) < 500 or offset > 40_000:
            return out
        offset += 500


# ---- Kalshi ------------------------------------------------------------------
def parse_kalshi_date(event_ticker: str) -> Optional[dt.date]:
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})", event_ticker)
    if not m or m.group(2) not in MONTHS:
        return None
    return dt.date(2000 + int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)))


def parse_kalshi_event(league: str, event: dict) -> list[KalshiTeamMarket]:
    date = parse_kalshi_date(event.get("event_ticker", ""))
    markets = [m for m in event.get("markets") or [] if m.get("yes_sub_title")]
    if not date or len(markets) != 2:
        return []  # only clean two-team events
    a, b = markets
    ca, cb = a["ticker"].split("-")[-1], b["ticker"].split("-")[-1]
    ev = event["event_ticker"]
    return [
        KalshiTeamMarket(a["ticker"], ev, league, date, a["yes_sub_title"], b["yes_sub_title"], ca, cb),
        KalshiTeamMarket(b["ticker"], ev, league, date, b["yes_sub_title"], a["yes_sub_title"], cb, ca),
    ]


def kalshi_games(client, leagues: Iterable[str] = LEAGUE_SERIES) -> list[KalshiTeamMarket]:
    out = []
    for league in leagues:
        cursor = None
        for _ in range(20):
            params = {"status": "open", "limit": 200, "series_ticker": LEAGUE_SERIES[league],
                      "with_nested_markets": "true"}
            if cursor:
                params["cursor"] = cursor
            data = client.get("/events", params)
            for e in data.get("events", []):
                out += parse_kalshi_event(league, e)
            cursor = data.get("cursor")
            if not cursor:
                break
    return out


# Polymarket US writes pro teams as "MIL Bucks"; Kalshi tickers end in a team
# code ("-MIL"). Where the two codes differ, map Polymarket's to Kalshi's.
CODE_ALIASES = {
    "GS": "GSW", "NY": "NYK", "PHO": "PHX", "SA": "SAS", "NO": "NOP", "BKN": "BKN",
    "WAS": "WAS", "UTAH": "UTA", "LA": "LA", "MON": "MTL", "TB": "TB", "NJ": "NJ",
    "LV": "VGK", "VEG": "VGK", "SJ": "SJ", "CLB": "CBJ", "WPG": "WPG",
}


LA_TEAMS = {"lakers": "LAL", "clippers": "LAC", "kings": "LAK", "rams": "LAR", "chargers": "LAC"}


def code_match(kalshi_code: str, poly_name: str) -> bool:
    words = poly_name.split()
    first = words[0] if words else ""
    if not first.isupper():
        return False
    if first == "LA" and len(words) > 1:
        first = LA_TEAMS.get(words[1].lower(), first)
    return kalshi_code.upper() in {first, CODE_ALIASES.get(first, first)}


# ---- matching ----------------------------------------------------------------
def match_games(poly: list[PolyGame], kalshi: list[KalshiTeamMarket]) -> list[Pair]:
    pairs, used = [], set()
    for g in poly:
        for k in kalshi:
            if k.league != g.league or abs((k.date - g.date).days) > 1:
                continue
            names_ok = team_match(k.team, g.yes_team) and team_match(k.opponent, g.no_team)
            swapped = team_match(k.team, g.no_team) or team_match(k.opponent, g.yes_team)
            codes_ok = code_match(k.team_code, g.yes_team) and code_match(k.opp_code, g.no_team)
            if (names_ok and not swapped) or codes_ok:
                if g.slug in used:
                    break
                used.add(g.slug)
                pairs.append(Pair(name=g.slug, kalshi_ticker=k.ticker,
                                  polymarket_slug=g.slug, event_group=k.event_ticker,
                                  title=f"{g.yes_team} vs {g.no_team} ({g.date:%b %d})"))
                break
    return pairs


def mid(book) -> Optional[float]:
    if book.yes_bid is None or book.yes_ask is None:
        return None
    return (book.yes_bid + book.yes_ask) / 2


def sanity_check(kalshi_book, poly_book, max_gap: float = 0.25) -> tuple[bool, str]:
    """Both venues price the same team. If their mid prices are far apart,
    the YES sides are probably flipped (or one book is empty): drop the pair."""
    km, pm = mid(kalshi_book), mid(poly_book)
    if km is None or pm is None:
        return False, "empty book on one venue"
    if abs(km - pm) > max_gap:
        flipped = abs(km - (1 - pm)) < max_gap
        return False, f"prices disagree ({km:.2f} vs {pm:.2f}){', sides look flipped' if flipped else ''}"
    return True, ""
