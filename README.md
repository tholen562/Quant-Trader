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
| Pair finder | `qt/pairfinder.py` | Suggests matching markets; numbers and dates must agree |
| Settlement | `qt/settle.py` | Records results and realized P&L for paper fills |
| Dashboard | `qt/dashboard.py` | HTML page: realized P&L vs expected edge (the 50% gate) |
| CLI | `qt/__main__.py` | `check`, `markets`, `find-pairs`, `raw-book`, `run`, `settle`, `dashboard`, `summary` |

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
python -m qt find-pairs                      # suggested pairs, as YAML to review
python -m qt markets kalshi --search "fed"   # or search each venue by hand
python -m qt raw-book poly <slug>            # confirm price units once
python -m qt run                             # collect + scan + paper trade
python -m qt settle                          # once markets resolve
python -m qt dashboard                       # writes data/dashboard.html
```

## Before trusting a signal

1. Run `raw-book poly <slug>` once and confirm Polymarket US prices are
   dollars (0 to 1) for the YES side. The docs don't state units.
2. Read both contracts' settlement rules for every pair in `pairs.yaml`.
3. Check the fee rates in `qt/fees.py` against each venue's current schedule.

## Running it on the Mac (always on)

```bash
bash ~/Claude/quant-trader/scripts/install-mac.sh   # one time
```

That installs a background service that starts at login, restarts if it
crashes, and keeps the Mac awake while plugged in. It scans every pair every
few seconds, rebuilds game pairs every 6 hours, and settles results and
updates `data/dashboard.html` hourly. Log: `data/daemon.log`.
After pulling new code: `scripts/restart-mac.sh`. To stop: `scripts/uninstall-mac.sh`.

## Running it on a cloud server instead

Use a small cloud server: `docker build -t qt .` then
`docker run -d --restart unless-stopped -v $PWD/.env:/app/.env -v $PWD/secrets:/app/secrets -v $PWD/data:/app/data -v $PWD/pairs.yaml:/app/pairs.yaml qt`.
