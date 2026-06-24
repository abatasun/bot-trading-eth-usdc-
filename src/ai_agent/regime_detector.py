"""Regime Detector: classify market condition dari data harga.

Cara Kerja (step by step):
==========================

1. Ambil N bar terakhir (default 100 bar 1H = ~4 hari)

2. Hitung 4 fitur statistik:
   a. TREND SLOPE: regresi linear harga → slope positif = uptrend
   b. VOLATILITY: standar deviasi return → tinggi = volatile
   c. ADX: Average Directional Index → tinggi = trending kuat
   d. RANGE RATIO: (high-low) / close rata-rata → lebar = volatile

3. Classify berdasarkan kombinasi fitur:

   ┌─────────────────────────────────────────────────────┐
   │ ADX >= 25 (trending)?                               │
   │   YES → slope > 0 → TRENDING_UP                    │
   │        slope < 0 → TRENDING_DOWN                    │
   │   NO  → volatility > threshold → VOLATILE          │
   │        volatility <= threshold → SIDEWAYS           │
   └─────────────────────────────────────────────────────┘

4. Smoothing: regime harus konsisten >= 3 bar berturut-turut
   sebelum dianggap "confirmed" (hindari flip-flop)

Output: MarketRegime enum + confidence score (0-1)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

import numpy as np

from src.models import Candle


class MarketRegime(str, Enum):
    TRENDING_UP = "trending_up"
    TRENDING_DOWN = "trending_down"
    VOLATILE = "volatile"
    SIDEWAYS = "sideways"
    UNKNOWN = "unknown"


@dataclass
class RegimeResult:
    """Hasil deteksi regime."""
    regime: MarketRegime = MarketRegime.UNKNOWN
    confidence: float = 0.0  # 0-1, seberapa yakin
    # Fitur yang dipakai untuk classify (untuk debugging/learning)
    features: dict = field(default_factory=dict)


@dataclass
class RegimeDetectorConfig:
    """Konfigurasi regime detector."""
    # Berapa bar untuk analisis
    lookback_bars: int = 100

    # ADX threshold: di atas ini = trending
    adx_trending_threshold: float = 25.0

    # Volatility threshold: di atas ini = volatile (bukan sideways)
    # Dihitung sebagai annualized volatility dari hourly returns
    volatility_high_threshold: float = 80.0  # 80% annualized
    volatility_low_threshold: float = 40.0   # di bawah ini = sideways

    # Smoothing: berapa bar berturut-turut regime harus sama
    min_consecutive: int = 3

    # Slope threshold: minimal slope untuk dianggap trending
    slope_min_abs: float = 0.5  # $/jam minimum


class RegimeDetector:
    """Deteksi market regime dari candle data + market data tambahan.

    Penggunaan:
        detector = RegimeDetector()
        result = detector.detect(candles_1h, market_snapshot=snapshot)
        print(result.regime)  # MarketRegime.VOLATILE
        print(result.confidence)  # 0.85
        print(result.features)  # {'adx': 18.5, 'volatility': 92.3, ...}
    """

    def __init__(self, config: Optional[RegimeDetectorConfig] = None):
        self.config = config or RegimeDetectorConfig()
        self._history: List[MarketRegime] = []

    def detect(self, candles: List[Candle], *, market_snapshot=None) -> RegimeResult:
        """Detect regime dari candle data + optional market snapshot.

        market_snapshot: MarketSnapshot dari market_data.fetch_market_snapshot()
        Kalau None, hanya pakai price data (backward compatible).
        """
        cfg = self.config

        if len(candles) < cfg.lookback_bars:
            return RegimeResult(regime=MarketRegime.UNKNOWN, confidence=0.0)

        # Ambil N bar terakhir
        recent = candles[-cfg.lookback_bars:]
        closes = np.array([c.close for c in recent], dtype=float)
        highs = np.array([c.high for c in recent], dtype=float)
        lows = np.array([c.low for c in recent], dtype=float)

        # ── Fitur 1: Trend Slope (regresi linear) ──────────────────
        x = np.arange(len(closes), dtype=float)
        x_mean = x.mean()
        y_mean = closes.mean()
        slope = np.sum((x - x_mean) * (closes - y_mean)) / np.sum((x - x_mean) ** 2)

        # ── Fitur 2: Volatility (annualized dari hourly returns) ───
        returns = np.diff(closes) / closes[:-1]
        hourly_vol = float(np.std(returns))
        annualized_vol = hourly_vol * np.sqrt(8760) * 100

        # ── Fitur 3: ADX (simplified) ─────────────────────────────
        adx_val = self._simple_adx(highs, lows, closes)

        # ── Fitur 4: Range ratio ──────────────────────────────────
        avg_range = float(np.mean(highs - lows))
        avg_close = float(np.mean(closes))
        range_ratio = (avg_range / avg_close * 100) if avg_close > 0 else 0

        features = {
            "slope_per_bar": float(slope),
            "annualized_vol_pct": float(annualized_vol),
            "adx": float(adx_val),
            "range_ratio_pct": float(range_ratio),
            "lookback_bars": cfg.lookback_bars,
        }

        # ── Fitur 5-9: Market data tambahan (kalau tersedia) ──────
        if market_snapshot is not None:
            if market_snapshot.btc_dominance is not None:
                features["btc_dominance"] = market_snapshot.btc_dominance
            if market_snapshot.eth_funding_rate is not None:
                features["eth_funding_rate"] = market_snapshot.eth_funding_rate
            if market_snapshot.eth_open_interest_usd is not None:
                features["eth_oi_usd"] = market_snapshot.eth_open_interest_usd
            if market_snapshot.fear_greed_index is not None:
                features["fear_greed"] = market_snapshot.fear_greed_index
            if market_snapshot.eth_gas_gwei is not None:
                features["eth_gas_gwei"] = market_snapshot.eth_gas_gwei

        # ── Classification ────────────────────────────────────────
        regime, confidence = self._classify(slope, annualized_vol, adx_val, range_ratio)

        # ── Boost/override dari market data ───────────────────────
        if market_snapshot is not None:
            regime, confidence = self._apply_market_signals(
                regime, confidence, market_snapshot
            )

        # ── Smoothing ─────────────────────────────────────────────
        self._history.append(regime)
        if len(self._history) > 20:
            self._history = self._history[-20:]

        confirmed = self._is_confirmed(regime)
        if not confirmed:
            prev = self._last_confirmed()
            if prev is not None:
                regime = prev
                confidence *= 0.7

        return RegimeResult(regime=regime, confidence=confidence, features=features)

    def _apply_market_signals(
        self, regime: MarketRegime, confidence: float, snapshot
    ) -> tuple[MarketRegime, float]:
        """Override/boost regime berdasarkan market data tambahan.

        Logic:
        - Fear & Greed <= 20 (Extreme Fear) + funding negatif = VOLATILE (panic)
        - Fear & Greed >= 80 (Extreme Greed) + funding tinggi = VOLATILE (euphoria)
        - Funding rate > 0.05% = overleveraged, kemungkinan koreksi
        - BTC dominance naik cepat = alt season berakhir, ETH bearish
        """
        fg = snapshot.fear_greed_index
        funding = snapshot.eth_funding_rate

        # Extreme Fear + negative funding = panic/capitulation
        if fg is not None and fg <= 20:
            if funding is not None and funding < 0:
                # Override ke VOLATILE dengan high confidence
                return MarketRegime.VOLATILE, min(1.0, confidence + 0.3)
            # Extreme fear saja = boost confidence kalau sudah trending down
            if regime == MarketRegime.TRENDING_DOWN:
                confidence = min(1.0, confidence + 0.2)

        # Extreme Greed + high funding = euphoria, siap koreksi
        if fg is not None and fg >= 80:
            if funding is not None and funding > 0.0005:  # 0.05%
                return MarketRegime.VOLATILE, min(1.0, confidence + 0.2)
            if regime == MarketRegime.TRENDING_UP:
                confidence = min(1.0, confidence + 0.15)

        # Very high funding = overleveraged (>0.1% per 8h = 0.3%/day)
        if funding is not None and abs(funding) > 0.001:
            # Market kemungkinan akan volatile (liquidation cascade)
            if regime == MarketRegime.SIDEWAYS:
                return MarketRegime.VOLATILE, 0.6

        return regime, confidence

    def _classify(
        self, slope: float, vol: float, adx: float, range_ratio: float
    ) -> tuple[MarketRegime, float]:
        """Rule-based classification."""
        cfg = self.config

        # Trending? (ADX tinggi)
        if adx >= cfg.adx_trending_threshold:
            if slope > cfg.slope_min_abs:
                # Confidence berdasar seberapa kuat ADX
                conf = min(1.0, adx / 40.0)
                return MarketRegime.TRENDING_UP, conf
            elif slope < -cfg.slope_min_abs:
                conf = min(1.0, adx / 40.0)
                return MarketRegime.TRENDING_DOWN, conf
            else:
                # ADX tinggi tapi slope datar = volatile (choppy trend)
                conf = 0.6
                return MarketRegime.VOLATILE, conf

        # Tidak trending → cek volatility
        if vol >= cfg.volatility_high_threshold:
            conf = min(1.0, vol / 120.0)
            return MarketRegime.VOLATILE, conf
        elif vol <= cfg.volatility_low_threshold:
            conf = min(1.0, (cfg.volatility_low_threshold - vol) / 20.0 + 0.5)
            return MarketRegime.SIDEWAYS, conf
        else:
            # Zona abu-abu
            conf = 0.4
            return MarketRegime.SIDEWAYS, conf

    def _simple_adx(self, highs, lows, closes, period: int = 14) -> float:
        """Simplified ADX calculation."""
        n = len(closes)
        if n < period * 2 + 1:
            return 0.0

        # True Range
        tr = np.zeros(n)
        tr[0] = highs[0] - lows[0]
        for i in range(1, n):
            tr[i] = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )

        # +DM, -DM
        pdm = np.zeros(n)
        ndm = np.zeros(n)
        for i in range(1, n):
            up = highs[i] - highs[i - 1]
            dn = lows[i - 1] - lows[i]
            if up > dn and up > 0:
                pdm[i] = up
            if dn > up and dn > 0:
                ndm[i] = dn

        # Wilder smoothing
        atr = np.zeros(n)
        sm_pdm = np.zeros(n)
        sm_ndm = np.zeros(n)
        atr[period] = np.mean(tr[1:period + 1])
        sm_pdm[period] = np.mean(pdm[1:period + 1])
        sm_ndm[period] = np.mean(ndm[1:period + 1])

        for i in range(period + 1, n):
            atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period
            sm_pdm[i] = (sm_pdm[i - 1] * (period - 1) + pdm[i]) / period
            sm_ndm[i] = (sm_ndm[i - 1] * (period - 1) + ndm[i]) / period

        # DI dan DX
        dx_vals = []
        for i in range(period, n):
            if atr[i] == 0:
                continue
            pdi = 100 * sm_pdm[i] / atr[i]
            ndi = 100 * sm_ndm[i] / atr[i]
            denom = pdi + ndi
            if denom > 0:
                dx_vals.append(100 * abs(pdi - ndi) / denom)

        if len(dx_vals) < period:
            return 0.0

        # ADX = rata-rata DX terakhir
        adx = float(np.mean(dx_vals[-period:]))
        return adx

    def _is_confirmed(self, regime: MarketRegime) -> bool:
        """Cek apakah regime konsisten N bar terakhir."""
        n = self.config.min_consecutive
        if len(self._history) < n:
            return False
        return all(r == regime for r in self._history[-n:])

    def _last_confirmed(self) -> Optional[MarketRegime]:
        """Cari regime terakhir yang pernah confirmed."""
        n = self.config.min_consecutive
        for i in range(len(self._history) - n, -1, -1):
            if i < 0:
                break
            window = self._history[i:i + n]
            if len(window) == n and len(set(window)) == 1:
                return window[0]
        return None
