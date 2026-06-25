"""Demo AI Agent: lihat regime detection + adaptive tuning beraksi.

Jalankan:
    .venv\Scripts\python.exe scripts\demo_ai_agent.py

Output: regime saat ini + bagaimana parameter di-adjust.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp

from src.ai_agent import RegimeDetector, AdaptiveTuner, MarketRegime
from src.ai_agent.regime_detector import RegimeDetectorConfig
from src.accumulator_swing.policy import SwingPolicyConfig
from src.config import load_settings
from src.data.ohlcv import OHLCVClient


async def main():
    settings = load_settings()
    cfg_base = SwingPolicyConfig.from_settings(settings)

    print("=" * 60)
    print("  AI AGENT DEMO: Regime Detection + Adaptive Tuning")
    print("=" * 60)
    print()

    # Fetch data live
    print("Fetching 200 candle 1H dari Binance...", flush=True)
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session, settings.pool_address,
            settings.ohlcv_provider,
            settings.dexscreener_pair_url,
        )
        candles = await client.get("1h", limit=200)

    if not candles:
        print("ERROR: tidak dapat data candle.")
        return

    price = candles[-1].close
    print(f"Data: {len(candles)} bar 1H, harga terakhir ${price:.2f}")
    print()

    # ── Step 1: Detect Regime ─────────────────────────────────────
    print("-" * 60)
    print("STEP 1: REGIME DETECTION (with market data)")
    print("-" * 60)
    print()
    print("Cara kerja:")
    print("  1. Ambil 100 bar terakhir (harga ETH)")
    print("  2. Fetch data tambahan: BTC.D, Funding, OI, Fear&Greed, Gas")
    print("  3. Hitung fitur statistik + combine dengan market signals")
    print("  4. Classify regime")
    print()

    # Fetch market data tambahan
    print("Fetching market data tambahan...", flush=True)
    from src.ai_agent.market_data import fetch_market_snapshot
    async with aiohttp.ClientSession() as session2:
        snapshot = await fetch_market_snapshot(session2)
    print(f"  Market: {snapshot.summary()}")
    print()

    detector = RegimeDetector(RegimeDetectorConfig(lookback_bars=100))
    result = detector.detect(candles, market_snapshot=snapshot)

    regime_emoji = {
        MarketRegime.TRENDING_UP: "📈",
        MarketRegime.TRENDING_DOWN: "📉",
        MarketRegime.VOLATILE: "🌊",
        MarketRegime.SIDEWAYS: "😴",
        MarketRegime.UNKNOWN: "❓",
    }

    print(f"  Regime terdeteksi: {regime_emoji.get(result.regime, '')} {result.regime.value}")
    print(f"  Confidence       : {result.confidence:.0%}")
    print()
    print("  Fitur yang dihitung:")
    for key, val in result.features.items():
        print(f"    {key:<25}: {val:.4f}")
    print()

    # Explain classification
    print("  Logika klasifikasi:")
    adx = result.features.get("adx", 0)
    slope = result.features.get("slope_per_bar", 0)
    vol = result.features.get("annualized_vol_pct", 0)
    if adx >= 25:
        print(f"    ADX {adx:.1f} >= 25 -> TRENDING")
        if slope > 0:
            print(f"    Slope {slope:.2f} > 0 -> UP")
        else:
            print(f"    Slope {slope:.2f} < 0 -> DOWN")
    else:
        print(f"    ADX {adx:.1f} < 25 -> NOT trending")
        if vol >= 80:
            print(f"    Volatility {vol:.1f}% >= 80% -> VOLATILE")
        elif vol <= 40:
            print(f"    Volatility {vol:.1f}% <= 40% -> SIDEWAYS")
        else:
            print(f"    Volatility {vol:.1f}% (40-80%) -> SIDEWAYS (borderline)")
    print()

    # ── Step 2: Adaptive Tuning ───────────────────────────────────
    print("-" * 60)
    print("STEP 2: ADAPTIVE PARAMETER TUNING")
    print("-" * 60)
    print()
    print("Cara kerja:")
    print("  Berdasarkan regime, adjust parameter swing bot:")
    print()

    tuner = AdaptiveTuner()
    cfg_adjusted = tuner.adjust(cfg_base, result)

    # Tampilkan perbandingan
    print(f"  {'Parameter':<25} {'Base (default)':<18} {'Adjusted':<18} {'Perubahan'}")
    print(f"  {'-'*80}")

    params = [
        ("sell_rsi_min", cfg_base.sell_rsi_min, cfg_adjusted.sell_rsi_min),
        ("sell_dist_ema_pct", cfg_base.sell_dist_ema_pct, cfg_adjusted.sell_dist_ema_pct),
        ("sell_cooldown_hours", cfg_base.sell_cooldown_hours, cfg_adjusted.sell_cooldown_hours),
        ("buy_rsi_max", cfg_base.buy_rsi_max, cfg_adjusted.buy_rsi_max),
        ("buy_tranche_pct", cfg_base.buy_tranche_pct, cfg_adjusted.buy_tranche_pct),
        ("buy_cooldown_hours", cfg_base.buy_cooldown_hours, cfg_adjusted.buy_cooldown_hours),
    ]

    for name, base_val, adj_val in params:
        if base_val != adj_val:
            change = f"{'↑' if adj_val > base_val else '↓'} {abs(adj_val - base_val):.2f}"
        else:
            change = "= (tidak berubah)"
        print(f"  {name:<25} {base_val:<18.2f} {adj_val:<18.2f} {change}")

    print()
    print(f"  Tuner summary: {tuner.summary()}")
    print()

    # ── Step 3: Apa artinya untuk trading ─────────────────────────
    print("-" * 60)
    print("STEP 3: IMPLIKASI UNTUK TRADING")
    print("-" * 60)
    print()

    if result.regime == MarketRegime.TRENDING_UP:
        print("  Market sedang UPTREND:")
        print("  -> Bot TIDAK AKAN JUAL (sell threshold dinaikkan)")
        print("  -> Bot lebih mudah BUY saat pullback")
        print("  -> Strategi: hold ETH, beli dip")
    elif result.regime == MarketRegime.TRENDING_DOWN:
        print("  Market sedang DOWNTREND:")
        print("  -> Bot lebih mudah JUAL (protect capital)")
        print("  -> Bot beli dengan size KECIL (hati-hati)")
        print("  -> Strategi: kurangi exposure, tunggu reversal")
    elif result.regime == MarketRegime.VOLATILE:
        print("  Market sedang VOLATILE:")
        print("  -> Bot lebih AGRESIF (threshold turun)")
        print("  -> Cooldown lebih PENDEK (tangkap lebih banyak swing)")
        print("  -> Strategi: aktif trading, banyak peluang round-trip")
    elif result.regime == MarketRegime.SIDEWAYS:
        print("  Market sedang SIDEWAYS:")
        print("  -> Bot lebih SABAR (threshold naik)")
        print("  -> Sedikit peluang, hindari false signal")
        print("  -> Strategi: tunggu breakout, jangan overtrading")
    else:
        print("  Regime belum terdeteksi (data kurang atau transisi)")
        print("  -> Bot pakai parameter default")

    print()
    print("=" * 60)
    print("  CATATAN: AI Agent ini BELUM diintegrasikan ke bot live.")
    print("  Ini demo untuk melihat cara kerjanya.")
    print("  Integrasi ke runner bisa dilakukan setelah validasi.")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
