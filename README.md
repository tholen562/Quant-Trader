# quant-trader

Real-time edge detection on prediction markets (Kalshi, Polymarket US), with
stocks to follow. **Paper trading only for now**: nothing in this repo places
a real order. Live execution is added after paper trading passes its gate
(week 9 of the plan).

## What's here

| Part | File | Does |
| --- | --- | --- |
| Kalshi client | `qt/venues/kalshi.py` | Signed requests, open markets, order books (demo or prod) |
| Polymarket US client | `qt/venues/polymarket_us.py` | Public markets and order books, no key needed |
| Fees | `qt/fees.py` | Taker fee formula, so edge is always measured after costs |
| Arb scanner | `qt/arb.py` | Same event on both venues: YES + NO for less than $1 after fees |
| Risk layer | `qt/risk.py` | 2% per trade, 10% per event, 5% daily stop, 20% kill switch, stale-data check |
| Storage | `qt/store.py` | SQLite: every book snapshot, signal and paper fill |
| CLI | `qt/__main__.py` | `check`, `markets`, `raw-book`, `run`, `summary` |

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then fill in your Kalshi demo key
mkdir -p secrets && chmod 700 secrets   # put the Kalshi private key file here
cp pairs.example.yaml pairs.yaml
pytest -q                       # offline tests
python -m qt check              # tests both venues and your key
```

## Daily use

```bash
python -m qt markets kalshi --search "fed"   # find matching markets
python -m qt markets poly --search "fed"
python -m qt raw-book poly <slug>            # confirm price units once
python -m qt run                             # collect + scan + paper trade
python -m qt summary
```

## Before trusting a signal

1. Run `raw-book poly <slug>` once and confirm Polymarket US prices are
   dollars (0 to 1) for the YES side. The docs don't state units.
2. Read both contracts' settlement rules for every pair in `pairs.yaml`.
3. Check the fee rates in `qt/fees.py` against each venue's current schedule.

## Running it around the clock

Use a small cloud server: `docker build -t qt .` then
`docker run -d --restart unless-stopped -v $PWD/.env:/app/.env -v $PWD/secrets:/app/secrets -v $PWD/data:/app/data -v $PWD/pairs.yaml:/app/pairs.yaml qt`.
