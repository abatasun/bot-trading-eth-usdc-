"""Evaluasi strategi pada beberapa window pasar BERBEDA.

Ide: kalau strategi punya edge sejati, ia harus profit di mayoritas
window dan minimal break-even di sisanya. Strategi yang hanya kebetulan
profit di satu periode akan gagal di window lain.

Cara kerja:

1. Ambil sekali jumlah candle besar (mis. 2000 = ~83 hari).
2. Iris menjadi N window non-overlapping (default 4 window @ 500 bar).
3. Untuk tiap window: jalankan tiap skenario dengan biaya realistis.
4. Tampilkan:
   - Tabel hasil per window per skenario.
   - Karakteristik regime tiap window (ADX rata-rata, % trend, drift).
   - Skor agregat: banyaknya window dengan PF >= threshold dan total PnL.

Skenario default:

- ``baseline``           : pullback eksisting.
- ``breakout-atr``       : breakout standalone.
- ``regime-gated-bo``    : breakout DI-GATE oleh regime detector
                            (hanya entry saat regime trend_up & smoothed).
- ``regime-gated-pb``    : pullback DI-GATE oleh regime detector
                            (sebagai pembanding apakah gating menyembuhkan
                            pullback).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from dataclasses import dataclass
from typing import List, Tuple

import aiohttp
import numpy as np

from src.backtest.costs import CostModel
from src.backtest.metrics import PerformanceMetrics
from src.backtest.runner import run_backtest
from src.config import Settings, load_settings
from src.data.ohlcv import OHLCVClient
from src.indicators.technical import adx
from src.models import Candle


# ── Skenario dipilih agar perbedaannya struktural, bukan tweak parameter ──
SCENARIOS = [
    ("baseline", {"strategy": "pullback", "enable_trailing": True, "enable_early_entry": True}),
    ("breakout-atr", {"strategy": "breakout"}),
    ("regime-gated-bo", {"strategy": "regime_gated", "regime_inner_strategy": "breakout",
                         "regime_allow_entry": "trend_up"}),
    ("bb-meanrev", {"strategy": "bb_meanrev"}),
    ("regime-gated-bb", {"strategy": "regime_gated", "regime_inner_strategy": "bb_meanrev",
                         "regime_allow_entry": "range"}),
]


@dataclass
class WindowSummary:
    idx: int
    n_bars: int
    price_start: float
    price_end: float
    adx_mean: float
    pct_trending: float
    drift_pct_per_bar: float


def _summarize_window(c1: List[Candle]) -> WindowSummary:
    closes = np.array([c.close for c in c1], dtype=float)
    highs = np.array([c.high for c in c1], dtype=float)
    lows = np.array([c.low for c in c1], dtype=float)
    rets = np.diff(closes) / closes[:-1]
    a = adx(highs, lows, closes, 14)
    a_valid = a[~np.isnan(a)]
    return WindowSummary(
        idx=0,
        n_bars=len(c1),
        price_start=float(closes[0]),
        price_end=float(closes[-1]),
        adx_mean=float(a_valid.mean()) if len(a_valid) else float("nan"),
        pct_trending=float((a_valid >= 22).mean() * 100) if len(a_valid) else 0.0,
        drift_pct_per_bar=float(np.mean(rets) * 100) if len(rets) else 0.0,
    )


def _slice_windows(c1: List[Candle], c4: List[Candle], n_windows: int) -> List[Tuple[List[Candle], List[Candle]]]:
    """Pisahkan jadi N window non-overlapping di 1H, lalu samakan range 4H."""
    if n_windows < 2:
        return [(c1, c4)]
    size = len(c1) // n_windows
    out = []
    for i in range(n_windows):
        a = i * size
        b = (i + 1) * size if i < n_windows - 1 else len(c1)
        win_1h = c1[a:b]
        if not win_1h:
            continue
        # 4H window: filter berdasarkan timestamp
        ts_lo, ts_hi = win_1h[0].ts, win_1h[-1].ts
        win_4h = [c for c in c4 if ts_lo <= c.ts <= ts_hi]
        out.append((win_1h, win_4h))
    return out


def _run_scenario(base: Settings, override: dict, c1: List[Candle], c4: List[Candle], cost: CostModel) -> PerformanceMetrics:
    s = base.model_copy(update=override)
    res = run_backtest(s, c1, c4, base.account_equity_usd, cost_model=cost)
    return res.metrics


def _print_window_header(idx: int, ws: WindowSummary) -> None:
    roi_bh = (ws.price_end / ws.price_start - 1) * 100
    print(
        f"\n--- Window {idx + 1}: {ws.n_bars} bar  "
        f"(B&H {roi_bh:+.1f}%, ADX {ws.adx_mean:.1f}, trending {ws.pct_trending:.0f}%, "
        f"drift {ws.drift_pct_per_bar:+.4f}%/bar) ---"
    )


def _print_table(rows: List[Tuple[str, PerformanceMetrics]]) -> None:
    cols = [
        ("Trades", lambda m: f"{m.trades}"),
        ("Win%", lambda m: f"{m.win_rate*100:.1f}"),
        ("PnL$", lambda m: f"{m.pnl_usd:+,.0f}"),
        ("PF", lambda m: ("inf" if m.profit_factor == float("inf") else f"{m.profit_factor:.2f}")),
        ("Expect$", lambda m: f"{m.expectancy:+.2f}"),
        ("MaxDD%", lambda m: f"{m.max_drawdown_pct:.2f}"),
        ("ROI%", lambda m: f"{m.roi_pct:+.2f}"),
    ]
    name_w = max((len(name) for name, _ in rows), default=8)
    headers = ["Scenario"] + [c[0] for c in cols]
    widths = [name_w] + [max(len(h), 7) for h in headers[1:]]
    print("  " + "  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("  " + "  ".join("-" * w for w in widths))
    for name, m in rows:
        cells = [name.ljust(widths[0])]
        for (h, fn), w in zip(cols, widths[1:]):
            cells.append(fn(m).rjust(w))
        print("  " + "  ".join(cells))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Multi-window strategy evaluation")
    p.add_argument("--limit", type=int, default=2000, help="Total candle 1H (default 2000)")
    p.add_argument("--windows", type=int, default=4, help="Jumlah window (default 4)")
    return p.parse_args()


async def _amain(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.WARNING)
    base = load_settings()

    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(session, base.pool_address, base.ohlcv_provider, base.dexscreener_pair_url)
        print(f"Mengambil {args.limit} candle 1H & 4H...")
        c1 = await client.get("1h", limit=args.limit)
        c4 = await client.get("4h", limit=args.limit)

    cost = CostModel.from_settings(base)

    bar = "=" * 80
    print(f"\n{bar}")
    print(f"  MULTI-WINDOW EVALUATION  ({len(c1)} candle 1H, {args.windows} window)")
    print(f"  Cost per swap: {cost.total_swap_cost_pct*100:.4f}% + ${cost.gas_usd_per_swap}/swap")
    print(bar)

    windows = _slice_windows(c1, c4, args.windows)

    # Akumulator agregat per skenario
    aggregate_pnl = {name: 0.0 for name, _ in SCENARIOS}
    aggregate_pf_count = {name: 0 for name, _ in SCENARIOS}  # banyaknya window dgn PF>=1.3
    aggregate_neg_count = {name: 0 for name, _ in SCENARIOS}  # banyaknya window rugi
    aggregate_trades = {name: 0 for name, _ in SCENARIOS}

    for i, (w1, w4) in enumerate(windows):
        ws = _summarize_window(w1)
        _print_window_header(i, ws)

        rows: List[Tuple[str, PerformanceMetrics]] = []
        for name, override in SCENARIOS:
            m = _run_scenario(base, override, w1, w4, cost)
            rows.append((name, m))
            aggregate_pnl[name] += m.pnl_usd
            aggregate_trades[name] += m.trades
            if m.pnl_usd < 0:
                aggregate_neg_count[name] += 1
            if m.profit_factor != float("inf") and m.profit_factor >= 1.3:
                aggregate_pf_count[name] += 1
        _print_table(rows)

    # Ringkasan agregat
    print(f"\n{bar}")
    print(f"  RINGKASAN AGREGAT (semua {len(windows)} window)")
    print(bar)
    name_w = max(len(name) for name, _ in SCENARIOS)
    print(f"  {'Scenario'.ljust(name_w)}  {'Σ Trades':>10}  {'Σ PnL$':>10}  {'Win-Win':>8}  {'Lose-Win':>9}")
    print("  " + "-" * (name_w + 10 + 10 + 8 + 9 + 8))
    for name, _ in SCENARIOS:
        wins_pf = aggregate_pf_count[name]
        loses = aggregate_neg_count[name]
        print(
            f"  {name.ljust(name_w)}  "
            f"{aggregate_trades[name]:>10}  "
            f"{aggregate_pnl[name]:>+10,.0f}  "
            f"{wins_pf:>3}/{len(windows):<2}  "
            f"   {loses:>3}/{len(windows):<2}"
        )
    print()
    print("  Win-Win   = window dengan PF >= 1.3 (edge layak)")
    print("  Lose-Win  = window dengan PnL negatif (rugi)\n")


def main() -> None:
    args = parse_args()
    asyncio.run(_amain(args))


if __name__ == "__main__":
    main()
