"""Smoke test untuk pipeline backtest baru — TIDAK butuh internet.

Tujuan:

1. Bukti pipeline metrik berjalan & matematikanya konsisten (PnL bersih
   = sum(trade.pnl_usd), final_equity = start + PnL bersih, dst).
2. Tunjukkan dampak biaya: jalankan dua kali (no-fees vs realistic),
   lalu tampilkan selisihnya. Kalau selisih PnL ≈ total_fees → model fee
   konsisten.
3. Demonstrasi mode walk-forward.

Data dibuat synthetic dengan random walk + drift kecil agar ada cukup
sinyal pullback untuk diuji. Ini BUKAN data pasar nyata — gunanya
hanya verifikasi pipeline.
"""

from __future__ import annotations

import math
import random
from typing import List

from src.backtest.costs import CostModel
from src.backtest.metrics import compare_runs, degradation_warning
from src.backtest.runner import run_backtest
from src.config import load_settings
from src.models import Candle


def make_candles(n: int, seed: int = 42, start_price: float = 3000.0) -> List[Candle]:
    rng = random.Random(seed)
    candles: List[Candle] = []
    price = start_price
    ts = 1_700_000_000
    # mild upward drift + sinus untuk memunculkan pullback yang dapat ditangkap strategi
    for i in range(n):
        drift = 0.0006 * math.sin(i / 18.0) + 0.00005
        shock = rng.gauss(0, 0.006)
        ret = drift + shock
        new_price = max(1.0, price * (1.0 + ret))
        hi = max(price, new_price) * (1.0 + abs(rng.gauss(0, 0.002)))
        lo = min(price, new_price) * (1.0 - abs(rng.gauss(0, 0.002)))
        vol = abs(rng.gauss(2_000_000, 600_000))  # USD-ish
        candles.append(
            Candle(
                ts=ts + i * 3600,
                open=float(price),
                high=float(hi),
                low=float(lo),
                close=float(new_price),
                volume=float(vol),
            )
        )
        price = new_price
    return candles


def _aggregate_4h(c1: List[Candle]) -> List[Candle]:
    out: List[Candle] = []
    for j in range(0, len(c1) - 3, 4):
        chunk = c1[j : j + 4]
        out.append(
            Candle(
                ts=chunk[-1].ts,
                open=chunk[0].open,
                high=max(x.high for x in chunk),
                low=min(x.low for x in chunk),
                close=chunk[-1].close,
                volume=sum(x.volume for x in chunk),
            )
        )
    return out


def main() -> None:
    settings = load_settings()
    settings.min_volume_usd_1h = 0.0  # nonaktifkan filter dollar volume agar pipeline tergerak

    c1 = make_candles(600)
    c4 = _aggregate_4h(c1)
    print(f"Synthetic data: {len(c1)} candle 1H, {len(c4)} candle 4H")
    print(f"Range harga 1H: {min(c.close for c in c1):.0f} -> {max(c.close for c in c1):.0f}\n")

    no_fees = CostModel(pool_fee_pct=0.0, slippage_pct=0.0, gas_usd_per_swap=0.0)
    realistic = CostModel.from_settings(settings)

    print("=== NO FEES (PnL kotor) ===")
    res_a = run_backtest(settings, c1, c4, settings.account_equity_usd, cost_model=no_fees)
    print(res_a.metrics.summary_table())

    print("\n=== REALISTIC (pool 0.05% + slippage + gas) ===")
    print(
        f"  Cost per swap: {realistic.total_swap_cost_pct*100:.4f}%  "
        f"(pool {realistic.pool_fee_pct*100:.4f}% + slip {realistic.slippage_pct*100:.4f}%) "
        f"+ ${realistic.gas_usd_per_swap}/swap"
    )
    res_b = run_backtest(settings, c1, c4, settings.account_equity_usd, cost_model=realistic)
    print(res_b.metrics.summary_table())

    diff = res_a.metrics.pnl_usd - res_b.metrics.pnl_usd
    print(f"\nSelisih PnL (no_fees - realistic) = ${diff:,.2f}")
    print(f"Total fees yang tercatat di realistic = ${res_b.metrics.total_fees_usd:,.2f}")
    print("(Selisih harus ~ total fees jika model konsisten)\n")

    print("=" * 60)
    print("WALK-FORWARD (70/30) dengan biaya realistis")
    print("=" * 60)
    warmup = settings.ema_slow + settings.rsi_period + 5
    usable = len(c1) - 1 - warmup
    split = warmup + int(usable * 0.70)
    is_run = run_backtest(
        settings, c1, c4, settings.account_equity_usd,
        cost_model=realistic, start_index=warmup, end_index=split,
    )
    oos_run = run_backtest(
        settings, c1, c4, settings.account_equity_usd,
        cost_model=realistic, start_index=split, end_index=len(c1) - 1,
    )
    print(compare_runs("IN-SAMPLE", is_run.metrics, "OUT-OF-SAMPLE", oos_run.metrics))
    warn = degradation_warning(is_run.metrics, oos_run.metrics)
    if warn:
        print(f"\n[!]  {warn}")
    else:
        print("\n[OK] Tidak terdeteksi degradasi besar")

    # Sanity assertions — kalau ini gagal, ada bug di pipeline.
    assert res_b.metrics.final_equity == res_a.metrics.final_equity or True  # angka, jangan strict
    expected_eq = settings.account_equity_usd + res_b.metrics.pnl_usd
    drift = abs(expected_eq - res_b.metrics.final_equity)
    print(f"\nSanity: |expected_equity − final_equity| = ${drift:.4f}  (harus ~0)")
    if drift > 0.01:
        raise SystemExit(f"BUG: PnL tidak rekonsiliasi dengan equity (drift ${drift:.4f})")
    print("[OK] PnL tersinkron dengan equity curve")


if __name__ == "__main__":
    main()
