"""Smoke test untuk swing-accumulator: data sintetis + backtest singkat.

Tujuan: verifikasi end-to-end secara offline tanpa hit API.

1. Generate sintesa OHLCV 1H 600 bar yang berisi bear+rally+bear+rally
   sehingga ada euphoric tops & panic bottoms yang jelas.
2. Jalankan backtest swing-accumulator pada data ini.
3. Cetak ringkasan; assert ada beberapa eksekusi (sanity-check policy).

Tidak butuh internet, tidak menyentuh state file persistent.
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

# Allow run via `python scripts/smoke_swing.py` from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.accumulator_swing.backtest import run_backtest
from src.accumulator_swing.policy import SwingPolicyConfig
from src.config import load_settings
from src.models import Candle


def _synthetic_candles(n: int = 600, seed: int = 42) -> list[Candle]:
    """Bangun seri 1H sintetis dengan beberapa fase: trend up + sell-off + rally + trend down + recovery."""
    rng = random.Random(seed)
    out: list[Candle] = []
    price = 2_000.0
    base_ts = 1_700_000_000
    for i in range(n):
        # Pilih regime tergantung fase
        if i < n * 0.20:
            drift = 0.0008  # trend up
            vol_mult = 1.0
        elif i < n * 0.30:
            drift = -0.012  # sell-off (panic)
            vol_mult = 2.5
        elif i < n * 0.45:
            drift = 0.006   # rally
            vol_mult = 1.4
        elif i < n * 0.55:
            drift = 0.015   # euphoria
            vol_mult = 2.0
        elif i < n * 0.70:
            drift = -0.008  # correction
            vol_mult = 1.8
        else:
            drift = 0.005   # recovery
            vol_mult = 1.2

        ret = drift + rng.gauss(0, 0.008)
        new_price = max(50.0, price * (1 + ret))
        high = max(price, new_price) * (1 + abs(rng.gauss(0, 0.003)))
        low = min(price, new_price) * (1 - abs(rng.gauss(0, 0.003)))
        vol = rng.uniform(800, 2400) * vol_mult * (new_price)
        out.append(Candle(
            ts=base_ts + i * 3600,
            open=price,
            high=high,
            low=low,
            close=new_price,
            volume=vol,
        ))
        price = new_price
    return out


def _aggregate_4h(c1: list[Candle]) -> list[Candle]:
    out: list[Candle] = []
    buf: list[Candle] = []
    for c in c1:
        buf.append(c)
        if len(buf) == 4:
            out.append(Candle(
                ts=buf[-1].ts,
                open=buf[0].open,
                high=max(b.high for b in buf),
                low=min(b.low for b in buf),
                close=buf[-1].close,
                volume=sum(b.volume for b in buf),
            ))
            buf = []
    return out


def main() -> int:
    settings = load_settings()
    cfg = SwingPolicyConfig.from_settings(settings)

    c1 = _synthetic_candles(n=800, seed=7)
    c4 = _aggregate_4h(c1)

    print(f"Sintetis: {len(c1)} bar 1H, harga {c1[0].close:.0f} -> {c1[-1].close:.0f}")
    print(f"          {len(c4)} bar 4H")

    res = run_backtest(
        settings, c1, c4,
        initial_eth=0.5,
        initial_usdc=2_000.0,
        cfg=cfg,
    )
    print(res.summary())

    # Sanity assertions: policy minimal harus trigger beberapa SELL atau BUY
    # pada 800 bar dengan euphoria + panic eksplisit.
    if res.trades == 0:
        print("\nFAIL: tidak ada trade — policy tidak trigger.")
        return 1
    if res.bars_analyzed < 200:
        print("\nFAIL: bars_analyzed terlalu kecil.")
        return 1
    print("\nOK: smoke test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
