"""Writes a self-contained HTML dashboard from the database.

Open data/dashboard.html in a browser. The headline is the gate check:
realized P&L on settled trades next to the edge we expected to earn.
"""
from __future__ import annotations

import datetime as dt
import html
from pathlib import Path

from qt.settle import realized
from qt.store import Store


def _fmt_ts(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%b %d %H:%M")


def _sparkline(values: list[float], w: int = 640, h: int = 120) -> str:
    if len(values) < 2:
        return "<p class='muted'>Cumulative P&amp;L appears after two settled fills.</p>"
    lo, hi = min(values + [0]), max(values + [0])
    span = (hi - lo) or 1
    pts = " ".join(
        f"{i * w / (len(values) - 1):.1f},{h - (v - lo) / span * h:.1f}" for i, v in enumerate(values)
    )
    zero = h - (0 - lo) / span * h
    return (f"<svg viewBox='0 0 {w} {h}' width='100%' height='{h}' role='img' "
            f"aria-label='Cumulative realized P&amp;L'>"
            f"<line x1='0' x2='{w}' y1='{zero:.1f}' y2='{zero:.1f}' stroke='#bbb' stroke-dasharray='4 4'/>"
            f"<polyline points='{pts}' fill='none' stroke='#2563eb' stroke-width='2'/></svg>")


def build(store: Store, out_path: str = "data/dashboard.html") -> str:
    s = store.summary()
    fills = realized(store)
    total_pnl = round(sum(f["pnl"] for f in fills), 2)
    total_exp = round(sum(f["expected"] for f in fills), 2)
    ratio = (total_pnl / total_exp) if total_exp > 0 else None
    gate = ("not enough settled trades yet" if ratio is None
            else f"{ratio:.0%} of expected edge realized ({'passes' if ratio >= 0.5 else 'below'} the 50% gate)")

    cum, running = [], 0.0
    for f in fills:
        running += f["pnl"]
        cum.append(round(running, 4))

    signals = store.db.execute(
        "SELECT ts, pair, action, edge, max_contracts FROM signals ORDER BY ts DESC LIMIT 50"
    ).fetchall()
    sig_rows = "".join(
        f"<tr><td>{_fmt_ts(t)}</td><td>{html.escape(p)}</td><td>{html.escape(a)}</td>"
        f"<td class='num'>{e:+.3f}</td><td class='num'>{n:.0f}</td></tr>"
        for t, p, a, e, n in signals
    ) or "<tr><td colspan='5' class='muted'>No signals yet.</td></tr>"

    page = f"""<!DOCTYPE html><html><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width, initial-scale=1'>
<title>quant-trader dashboard</title>
<style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#111}}
h1{{font-size:22px;margin:0 0 4px}} .muted{{color:#666}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:16px 0}}
.tile{{border:1px solid #ddd;border-radius:8px;padding:12px}} .tile b{{display:block;font-size:22px}}
table{{width:100%;border-collapse:collapse;font-size:14px}} td,th{{padding:6px;border-bottom:1px solid #eee;text-align:left}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}
.links{{margin:0 0 16px}} .btn{{display:inline-block;padding:8px 14px;border-radius:8px;background:#111;color:#fff;text-decoration:none;font-weight:600;margin:0 8px 8px 0}}
.btn.ghost{{background:none;color:#111;border:1px solid #ccc}}
</style></head><body>
<p class='links'><a class='btn' href='https://predictions.draftkings.com' target='_blank' rel='noopener'>Open DraftKings Predictions &#8599;</a>
<a class='btn ghost' href='https://apps.apple.com/us/app/id6747457568' target='_blank' rel='noopener'>Get the iPhone app</a></p>
<h1>Paper trading: {html.escape(gate)}</h1>
<p class='muted'>Updated {dt.datetime.now().strftime('%b %d, %Y %H:%M')}. Paper mode, no real orders.</p>
<div class='tiles'>
<div class='tile'>Realized P&amp;L<b>${total_pnl:,.2f}</b></div>
<div class='tile'>Expected edge (settled)<b>${total_exp:,.2f}</b></div>
<div class='tile'>Signals logged<b>{s['signals']:,}</b></div>
<div class='tile'>Paper fills<b>{s['paper_fills']:,}</b></div>
<div class='tile'>Fees paid (paper)<b>${s['paper_fees_paid']:,.2f}</b></div>
<div class='tile'>Book snapshots<b>{s['book_snapshots']:,}</b></div>
</div>
<h2>Cumulative realized P&amp;L</h2>{_sparkline(cum)}
<h2>Latest signals</h2>
<table><tr><th>Time</th><th>Pair</th><th>Action</th><th class='num'>Edge $/ct</th><th class='num'>Size</th></tr>{sig_rows}</table>
</body></html>"""
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(page)
    return out_path
