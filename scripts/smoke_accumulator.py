"""Smoke test accumulator pada beberapa skenario synthetic.

Tujuan: validasi pipeline + tunjukkan sifat strategi di berbagai pasar.
Sintetis pakai random walk dengan drift + volatilitas terkontrol; ini
BUKAN data nyata, hanya untuk lihat bot bereaksi sesuai harapan:

- BULL_VOL : ETH naik tapi banyak dip → semua aturan harus trigger.
- BEAR     : ETH turun → drawdown sering, akumulasi banyak ETH harga rendah.
- SIDEWAYS : range → cuma weekly DCA yang aktif.
- CRASH    : penurunan tajam lalu pulih → bot harus beli di crash.
"""

from __future__ import annotations

import math
import random
from typing import List

from src.accumulator.backtest import run_backtest as accum_run
from src.accumulator.policy import AccumulatorConfig
from src.backtest.costs import CostModel
from src.config import load_settings
from src.models import Candle


def make_path(n: int, drift: float, vol: float, *, seed: int = 1, shocks: list[tuple[int, float]] | None = None) -> List[Candle]:
    """Random walk dengan drift; ``shocks`` = daftar (bar_index, return) untuk inject crash."""
    rng = random.Random(seed)
    out = []
    price = 3000.0
    ts = 1_700_000_000
    shock_map = dict(shocks or [])
    for i in range(n):
        ret = drift + rng.gauss(0, vol)
        if i in shock_map:
            ret = shock_map[i]
        new = max(1.0, price * (1.0 + ret))
        hi = max(price, new) * (1 + abs(rng.gauss(0, vol * 0.4)))
        lo = min(price, new) * (1 - abs(rng.gauss(0, vol * 0.4)))
        v = abs(rng.gauss(2_500_000, 600_000))
        out.append(Candle(ts=ts + i * 3600, open=price, high=hi, low=lo, close=new, volume=v))
        price = new
    return out


def show(label: str, c1: List[Candle], cfg: AccumulatorConfig, start_usdc: float) -> None:
    s = load_settings()
    cost = CostModel.from_settings(s)
    res = accum_run(s, c1, start_usdc, cfg, cost_model=cost)
    final_price = c1[-1].close
    first = c1[0].close
    cost_vs_market_pct = (
        (res.avg_cost_usd / res.market_avg_price - 1) * 100 if res.market_avg_price else 0.0
    )
    extra_eth_vs_weekly = (
        (res.total_eth / res.weekly_only_eth - 1) * 100 if res.weekly_only_eth else 0.0
    )
    print(
        f"  {label:<12}  ETH={res.total_eth:.4f}  "
        f"avg_cost=${res.avg_cost_usd:>7.2f}  "
        f"vs_market={cost_vs_market_pct:+.2f}%  "
        f"vs_weekly={extra_eth_vs_weekly:+.2f}%  "
        f"USD_in=${res.total_usd_in:>6,.0f}  "
        f"final$={res.final_value_usd:,.0f}  "
        f"trades={len(res.trades)}"
    )


def main() -> None:
    cfg = AccumulatorConfig(
        weekly_usd=50, weekly_interval_days=7, enable_weekly=True,
        dip_24h_pct=7.0, dip_24h_usd=100, dip_24h_cooldown_hours=24, enable_dip_24h=True,
        dd_pct=15.0, dd_lookback_days=30, dd_usd=200, dd_cooldown_hours=48, enable_dd=True,
    )
    start = 6300.0
    n = 24 * 240  # 240 hari = ~8 bulan

    print("=" * 80)
    print(f"  Accumulator smoke — {n//24} hari synthetic, start ${start:,.0f}, ")
    print("  weekly $50/wk, dip $100 (>=7%), drawdown $200 (>=15% dari ATH 30d)")
    print("=" * 80)

    print("\n  Header: ETH terkumpul | avg cost | cost vs market avg | ETH vs weekly-only")
    print()

    bull_vol = make_path(n, drift=+0.0008, vol=0.012, seed=10)
    show("BULL_VOL", bull_vol, cfg, start)

    bear = make_path(n, drift=-0.0006, vol=0.008, seed=11)
    show("BEAR", bear, cfg, start)

    sideways = make_path(n, drift=0.0, vol=0.005, seed=12)
    show("SIDEWAYS", sideways, cfg, start)

    crash_at = n // 3
    crash = make_path(
        n, drift=+0.0003, vol=0.007, seed=13,
        shocks=[(crash_at, -0.30), (crash_at + 1, -0.10)],
    )
    show("CRASH+REC", crash, cfg, start)

    # Buat tabel skenario "dip rules off" sebagai kontrol.
    print("\n  Kontrol (weekly only, untuk verifikasi dip rules berguna):")
    cfg_weekly_only = AccumulatorConfig(
        weekly_usd=50, weekly_interval_days=7, enable_weekly=True,
        enable_dip_24h=False, enable_dd=False,
    )
    show("BULL (w-only)",  bull_vol, cfg_weekly_only, start)
    show("BEAR (w-only)",  bear, cfg_weekly_only, start)
    show("CRASH (w-only)", crash, cfg_weekly_only, start)


if __name__ == "__main__":
    main()
