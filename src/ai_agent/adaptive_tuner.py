"""Adaptive Tuner: adjust parameter bot berdasarkan regime.

Cara Kerja:
===========

1. Regime Detector classify market → TRENDING_UP / DOWN / VOLATILE / SIDEWAYS

2. Adaptive Tuner punya "preset" parameter untuk setiap regime:

   ┌──────────────────────────────────────────────────────────────┐
   │ TRENDING_UP:                                                  │
   │   - Block SELL (jangan jual di uptrend, biarkan ETH naik)    │
   │   - Buy threshold normal (beli saat pullback di uptrend)     │
   │                                                               │
   │ TRENDING_DOWN:                                                │
   │   - Sell threshold TURUN (jual lebih cepat, protect capital) │
   │   - Block BUY atau buy size kecil (jangan catch knife)       │
   │                                                               │
   │ VOLATILE:                                                     │
   │   - Sell & Buy threshold TURUN (banyak peluang swing)        │
   │   - Tranche size normal (ambil peluang)                      │
   │                                                               │
   │ SIDEWAYS:                                                     │
   │   - Sell & Buy threshold NAIK (sangat sabar)                 │
   │   - Atau skip trading (tidak ada edge di sideways)           │
   └──────────────────────────────────────────────────────────────┘

3. Output: SwingPolicyConfig yang sudah di-adjust

Penting:
- Tuner TIDAK mengubah .env atau state file
- Hanya return config baru per tick
- Kalau regime UNKNOWN, pakai default (tidak adjust)
- Semua adjustment dalam batas aman (tidak bisa jadi terlalu agresif)
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Optional

from src.accumulator_swing.policy import SwingPolicyConfig
from src.ai_agent.regime_detector import MarketRegime, RegimeResult


@dataclass
class AdaptiveConfig:
    """Konfigurasi seberapa agresif tuner adjust parameter.

    Multiplier 1.0 = tidak berubah dari base config.
    """
    # TRENDING_UP adjustments
    trending_up_block_sell: bool = True       # Block sell di uptrend
    trending_up_buy_rsi_mult: float = 1.1     # Buy RSI sedikit lebih longgar

    # TRENDING_DOWN adjustments
    trending_down_sell_rsi_mult: float = 0.9  # Sell RSI turun (jual lebih cepat)
    trending_down_buy_size_mult: float = 0.5  # Buy size dikecilkan
    trending_down_block_buy: bool = False     # Opsional: block buy total

    # VOLATILE adjustments (banyak peluang)
    volatile_sell_rsi_mult: float = 0.95      # Sell RSI sedikit turun
    volatile_buy_rsi_mult: float = 1.05       # Buy RSI sedikit naik (lebih longgar)
    volatile_cooldown_mult: float = 0.75      # Cooldown lebih pendek

    # SIDEWAYS adjustments (sedikit peluang)
    sideways_sell_rsi_mult: float = 1.05      # Sell RSI naik (lebih sabar)
    sideways_buy_rsi_mult: float = 0.95       # Buy RSI turun (lebih ketat)
    sideways_skip_trading: bool = False       # Opsional: skip semua

    # Minimum confidence untuk apply adjustment
    min_confidence: float = 0.5


class AdaptiveTuner:
    """Adjust SwingPolicyConfig berdasarkan detected regime.

    Penggunaan:
        detector = RegimeDetector()
        tuner = AdaptiveTuner()

        # Setiap tick:
        regime_result = detector.detect(candles_1h)
        adjusted_cfg = tuner.adjust(base_cfg, regime_result)
        # Pakai adjusted_cfg untuk evaluate()
    """

    def __init__(self, config: Optional[AdaptiveConfig] = None):
        self.config = config or AdaptiveConfig()
        self.last_regime: Optional[MarketRegime] = None
        self.last_adjustment: str = "none"

    def adjust(
        self, base_cfg: SwingPolicyConfig, regime_result: RegimeResult
    ) -> SwingPolicyConfig:
        """Return config baru yang di-adjust berdasarkan regime.

        Tidak mutasi base_cfg — selalu return copy baru.
        """
        cfg = deepcopy(base_cfg)
        acfg = self.config

        regime = regime_result.regime
        confidence = regime_result.confidence
        self.last_regime = regime

        # Kalau confidence rendah atau unknown, jangan adjust
        if confidence < acfg.min_confidence or regime == MarketRegime.UNKNOWN:
            self.last_adjustment = "none (low confidence or unknown)"
            return cfg

        # ── TRENDING UP ───────────────────────────────────────────
        if regime == MarketRegime.TRENDING_UP:
            if acfg.trending_up_block_sell:
                # Naikkan sell threshold sangat tinggi = efektif block
                cfg.sell_rsi_min = min(95.0, cfg.sell_rsi_min * 1.2)
                cfg.sell_dist_ema_pct = cfg.sell_dist_ema_pct * 1.5
            # Buy sedikit lebih longgar (beli pullback di uptrend)
            cfg.buy_rsi_max = min(45.0, cfg.buy_rsi_max * acfg.trending_up_buy_rsi_mult)
            self.last_adjustment = (
                f"TRENDING_UP: sell blocked (RSI {cfg.sell_rsi_min:.0f}), "
                f"buy relaxed (RSI {cfg.buy_rsi_max:.0f})"
            )

        # ── TRENDING DOWN ─────────────────────────────────────────
        elif regime == MarketRegime.TRENDING_DOWN:
            # Sell lebih cepat (protect capital)
            cfg.sell_rsi_min = max(60.0, cfg.sell_rsi_min * acfg.trending_down_sell_rsi_mult)
            cfg.sell_dist_ema_pct = max(3.0, cfg.sell_dist_ema_pct * 0.7)
            # Buy size kecil atau block
            if acfg.trending_down_block_buy:
                cfg.buy_rsi_max = 10.0  # efektif block (RSI jarang < 10)
            else:
                cfg.buy_tranche_pct = cfg.buy_tranche_pct * acfg.trending_down_buy_size_mult
            self.last_adjustment = (
                f"TRENDING_DOWN: sell easier (RSI {cfg.sell_rsi_min:.0f}, "
                f"dist {cfg.sell_dist_ema_pct:.1f}%), "
                f"buy cautious (tranche {cfg.buy_tranche_pct*100:.0f}%)"
            )

        # ── VOLATILE ──────────────────────────────────────────────
        elif regime == MarketRegime.VOLATILE:
            # Lebih agresif: threshold turun, cooldown pendek
            cfg.sell_rsi_min = max(65.0, cfg.sell_rsi_min * acfg.volatile_sell_rsi_mult)
            cfg.buy_rsi_max = min(40.0, cfg.buy_rsi_max * acfg.volatile_buy_rsi_mult)
            cfg.sell_cooldown_hours = max(4.0, cfg.sell_cooldown_hours * acfg.volatile_cooldown_mult)
            cfg.buy_cooldown_hours = max(2.0, cfg.buy_cooldown_hours * acfg.volatile_cooldown_mult)
            self.last_adjustment = (
                f"VOLATILE: sell RSI {cfg.sell_rsi_min:.0f}, "
                f"buy RSI {cfg.buy_rsi_max:.0f}, "
                f"cooldown {cfg.sell_cooldown_hours:.0f}h/{cfg.buy_cooldown_hours:.0f}h"
            )

        # ── SIDEWAYS ──────────────────────────────────────────────
        elif regime == MarketRegime.SIDEWAYS:
            if acfg.sideways_skip_trading:
                # Block semua: set threshold impossible
                cfg.sell_rsi_min = 99.0
                cfg.buy_rsi_max = 1.0
                self.last_adjustment = "SIDEWAYS: all trading blocked"
            else:
                # Lebih sabar
                cfg.sell_rsi_min = min(90.0, cfg.sell_rsi_min * acfg.sideways_sell_rsi_mult)
                cfg.buy_rsi_max = max(20.0, cfg.buy_rsi_max * acfg.sideways_buy_rsi_mult)
                self.last_adjustment = (
                    f"SIDEWAYS: sell RSI {cfg.sell_rsi_min:.0f}, "
                    f"buy RSI {cfg.buy_rsi_max:.0f} (more patient)"
                )

        return cfg

    def summary(self) -> str:
        """Return ringkasan state tuner untuk logging."""
        return (
            f"regime={self.last_regime.value if self.last_regime else 'none'} | "
            f"adj={self.last_adjustment}"
        )
