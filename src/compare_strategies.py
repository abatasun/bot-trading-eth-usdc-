"""Bandingkan beberapa konfigurasi strategi pada DATA YANG SAMA.

Tiga skenario default dijalankan side-by-side dengan biaya realistis
yang identik supaya perbandingannya adil:

1. ``baseline``         : strategi pullback eksisting (apa adanya).
2. ``pullback-tweaked`` : pullback DENGAN dua perubahan struktural
                          (matikan trailing + matikan early_entry).
                          Hipotesis: avg_loss > avg_win di baseline,
                          jadi mematikan trailing seharusnya membuat
                          R:R 1:2 nominal terealisasi.
3. ``breakout-atr``     : Donchian breakout 20-bar + filter ADX >= 22
                          + exit ATR-based (2× SL, 4× TP).

Output: tabel ringkasan + verdict per skenario.

Pengambilan data dilakukan SATU KALI; skenario di-clone via
``model_copy(update=...)`` agar persis sama input candle-nya.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from dataclasses import dataclass
from typing import List, Tuple

import aiohttp

from src.backtest.costs import CostModel
from src.backtest.metrics import PerformanceMetrics
from src.backtest.runner import run_backtest
from src.config import Settings, load_settings
from src.data.ohlcv import OHLCVClient
from src.models import Candle


@dataclass
class Scenario:
    name: str
    settings: Settings


def _build_scenarios(base: Settings) -> List[Scenario]:
    return [
        Scenario(
            name="baseline",
            settings=base.model_copy(
                update={"strategy": "pullback", "enable_trailing": True, "enable_early_entry": True}
            ),
        ),
        Scenario(
            name="pullback-tweaked",
            settings=base.model_copy(
                update={"strategy": "pullback", "enable_trailing": False, "enable_early_entry": False}
            ),
        ),
        Scenario(
            name="breakout-atr",
            settings=base.model_copy(update={"strategy": "breakout"}),
        ),
    ]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Bandingkan 3 strategi pada data yang sama dengan biaya realistis"
    )
    p.add_argument("--limit", type=int, default=1500, help="Jumlah candle 1H (default 1500 = ~62 hari)")
    p.add_argument("--gas-usd", type=float, default=0.20)
    p.add_argument("--mev-bps", type=float, default=5.0)
    p.add_argument("--slip-ratio", type=float, default=0.5)
    p.add_argument("--debug", action="store_true")
    return p.parse_args()


async def _fetch(settings: Settings, limit: int) -> Tuple[List[Candle], List[Candle]]:
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session,
            settings.pool_address,
            settings.ohlcv_provider,
            settings.dexscreener_pair_url,
        )
        print(f"Mengambil {limit} candle 1H & 4H dari {settings.ohlcv_provider}...")
        c1 = await client.get("1h", limit=limit)
        c4 = await client.get("4h", limit=limit)
    return c1, c4


def _print_table(rows: List[Tuple[str, PerformanceMetrics]]) -> None:
    cols = [
        ("Trades", lambda m: f"{m.trades}"),
        ("WinRate%", lambda m: f"{m.win_rate*100:.1f}"),
        ("PnL$", lambda m: f"{m.pnl_usd:+,.0f}"),
        ("PF", lambda m: ("inf" if m.profit_factor == float("inf") else f"{m.profit_factor:.2f}")),
        ("Expect$", lambda m: f"{m.expectancy:+.2f}"),
        ("MaxDD%", lambda m: f"{m.max_drawdown_pct:.2f}"),
        ("Sharpe", lambda m: f"{m.sharpe_proxy:.2f}"),
        ("Fees$", lambda m: f"{m.total_fees_usd:.0f}"),
        ("ROI%", lambda m: f"{m.roi_pct:+.2f}"),
    ]

    name_w = max(len(name) for name, _ in rows + [("Scenario", None)])  # type: ignore[list-item]
    headers = ["Scenario"] + [c[0] for c in cols]
    widths = [name_w] + [max(len(h), 8) for h in headers[1:]]

    print("  " + "  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("  " + "  ".join("-" * w for w in widths))
    for name, m in rows:
        cells = [name.ljust(widths[0])]
        for (h, fn), w in zip(cols, widths[1:]):
            cells.append(fn(m).rjust(w))
        print("  " + "  ".join(cells))


def _verdict_line(name: str, m: PerformanceMetrics) -> str:
    if m.trades < 10:
        return f"  [{name}] trades={m.trades} → DATA TIDAK CUKUP untuk simpulan"
    if m.profit_factor == float("inf"):
        return f"  [{name}] tidak ada loss (PF inf) → kemungkinan sample kecil/lucky run"
    if m.profit_factor < 1.0 or m.expectancy <= 0:
        return f"  [{name}] PF={m.profit_factor:.2f} expect={m.expectancy:+.2f} → TIDAK ADA EDGE"
    if m.profit_factor < 1.3:
        return f"  [{name}] PF={m.profit_factor:.2f} → marjinal, sensitif terhadap biaya"
    if m.profit_factor < 2.0:
        return f"  [{name}] PF={m.profit_factor:.2f} → ada indikasi edge, validasi walk-forward"
    return f"  [{name}] PF={m.profit_factor:.2f} → bagus di backtest, hati-hati overfit"


async def _run(args: argparse.Namespace) -> None:
    if args.debug:
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
    else:
        logging.basicConfig(level=logging.WARNING)

    base = load_settings()
    c1, c4 = await _fetch(base, args.limit)

    cost = CostModel.from_settings(
        base,
        realistic_slippage_ratio=args.slip_ratio,
        mev_extra_bps=args.mev_bps,
        gas_usd_per_swap=args.gas_usd,
    )

    bar = "=" * 70
    print(f"\n{bar}")
    print("  COMPARE STRATEGIES — biaya realistis identik untuk semua skenario")
    print(bar)
    print(f"  Data 1H / 4H      : {len(c1)} / {len(c4)} candle")
    print(f"  Cost per swap     : {cost.total_swap_cost_pct*100:.4f}%  + ${cost.gas_usd_per_swap}/swap")
    print(f"  Equity awal       : ${base.account_equity_usd:,.0f}")
    print(bar + "\n")

    scenarios = _build_scenarios(base)
    results: List[Tuple[str, PerformanceMetrics]] = []
    for s in scenarios:
        res = run_backtest(s.settings, c1, c4, base.account_equity_usd, cost_model=cost)
        results.append((s.name, res.metrics))

    _print_table(results)

    print()
    print("=" * 70)
    print("  VERDICT")
    print("=" * 70)
    for name, m in results:
        print(_verdict_line(name, m))
    print()

    # Pemenang sederhana berdasarkan profit factor (dengan minimal 10 trade).
    valid = [(n, m) for n, m in results if m.trades >= 10 and m.profit_factor != float("inf")]
    if valid:
        best = max(valid, key=lambda kv: kv[1].profit_factor)
        print(f"Skenario terbaik (trades>=10): {best[0]} (PF={best[1].profit_factor:.2f})\n")
    else:
        print("Tidak ada skenario dengan trades>=10 dan PF terbatas → "
              "perpanjang --limit atau pertimbangkan strategi lain.\n")


def main() -> None:
    args = parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
