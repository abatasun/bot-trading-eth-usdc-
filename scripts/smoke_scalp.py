"""Smoke test scalp-accumulator: data sintetis + backtest singkat.

Verifikasi end-to-end tanpa hit API:
1. Generate sintesa OHLCV 5m 2000 bar (micro trends + spikes)
2. Jalankan backtest scalp-accumulator
3. Cetak ringkasan; assert ada beberapa eksekusi
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.accumulator_scalp.backtest import run_backtest
from src.accumulator_scalp.policy import ScalpPolicyConfig
from src.config import load_settings
from src.models import Candle


def _synthetic_candles(n: int = 2000, seed: int = 42) -> list[Candle]:
    """Bangun seri 5m sintetis dengan micro-trends dan spikes yang jelas.

    Dibuat agar RSI(7) bisa hit 65+ dan 35- dalam beberapa fase.
    """
    rng = random.Random(seed)
    out: list[Candle] = []
    price = 2_500.0
    base_ts = 1_770_000_000
    for i in range(n):
        # Micro regime changes setiap ~100 bar (lebih sering)
        phase = (i // 100) % 8
        if phase == 0:
            drift = 0.0005   # mild up
            vol_mult = 1.0
        elif phase == 1:
            drift = 0.004    # strong micro rally (RSI akan naik cepat)
            vol_mult = 2.5
        elif phase == 2:
            drift = 0.002    # continued up (RSI stays high)
            vol_mult = 2.0
        elif phase == 3:
            drift = -0.005   # sharp dump (RSI drops fast)
            vol_mult = 3.0
        elif phase == 4:
            drift = -0.003   # continued down
            vol_mult = 2.2
        elif phase == 5:
            drift = 0.001    # recovery start
            vol_mult = 1.8
        elif phase == 6:
            drift = 0.003    # rally
            vol_mult = 2.3
        else:
            drift = -0.002   # pullback
            vol_mult = 1.5

        ret = drift + rng.gauss(0, 0.004)
        new_price = max(100.0, price * (1 + ret))
        high = max(price, new_price) * (1 + abs(rng.gauss(0, 0.002)))
        low = min(price, new_price) * (1 - abs(rng.gauss(0, 0.002)))
        vol = rng.uniform(300, 1200) * vol_mult * (new_price / 1000)
        out.append(Candle(
            ts=base_ts + i * 300,  # 5m = 300s
            open=price,
            high=high,
            low=low,
            close=new_price,
            volume=vol,
        ))
        price = new_price
    return out


def main() -> int:
    settings = load_settings()
    cfg = ScalpPolicyConfig.from_settings(settings)

    candles = _synthetic_candles(n=2000, seed=7)
    print(f"Sintetis: {len(candles)} bar 5m, harga {candles[0].close:.0f} -> {candles[-1].close:.0f}")

    res = run_backtest(
        settings, candles,
        initial_eth=0.5,
        initial_usdc=2_000.0,
        cfg=cfg,
    )
    print(res.summary())

    if res.trades == 0:
        print("\nFAIL: tidak ada trade - policy tidak trigger.")
        return 1
    if res.bars_analyzed < 100:
        print("\nFAIL: bars_analyzed terlalu kecil.")
        return 1
    print(f"\nOK: smoke test passed. {res.trades} trades, {res.round_trips} round-trips.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
