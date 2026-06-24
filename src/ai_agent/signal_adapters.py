"""Signal adapters for the Trading Decision Agent.

Each adapter knows how to read a specific signal source and convert
its raw output into a NormalizedSignal for uniform processing by the
composite scorer.

Adapter types:
- In-process: RegimeDetectorAdapter, RSIDivergenceAdapter, MLClassifierAdapter
  Accept the detector/classifier instance as a constructor parameter.
- File-based: BottomDetectorMultiAdapter, BottomDetectorMacroAdapter
  Read JSON state files written by external processes.
- Computed: PriceActionAdapter
  Computes signals directly from candle data.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import List, Optional, Protocol, runtime_checkable

import numpy as np

from src.models import Candle

from src.ai_agent.models import NormalizedSignal, SignalDirection

logger = logging.getLogger("ai_agent.adapters")


# ─── Protocol ─────────────────────────────────────────────────────────────────


@runtime_checkable
class SignalAdapter(Protocol):
    """Protocol for signal source adapters.

    Each adapter exposes a source_id and an async fetch() method that
    returns a NormalizedSignal or None on failure.
    """

    source_id: str

    async def fetch(self) -> Optional[NormalizedSignal]:
        """Fetch latest signal. Returns None on failure."""
        ...


# ─── Regime Detector Adapter ──────────────────────────────────────────────────


class RegimeDetectorAdapter:
    """Reads from an in-process RegimeDetector instance.

    Converts MarketRegime + confidence into a NormalizedSignal with:
    - TRENDING_UP → bullish
    - TRENDING_DOWN → bearish
    - VOLATILE / SIDEWAYS / UNKNOWN → neutral
    - strength = regime confidence (0.0-1.0)
    """

    source_id: str = "regime_detector"

    def __init__(self, detector, candles_provider=None):
        """Initialize with a RegimeDetector instance.

        Parameters
        ----------
        detector : RegimeDetector
            The regime detector instance to read from.
        candles_provider : callable, optional
            Async callable that returns List[Candle] for detection.
            If None, the adapter will use the detector's last result.
        """
        self._detector = detector
        self._candles_provider = candles_provider
        self._last_result = None

    async def fetch(self) -> Optional[NormalizedSignal]:
        """Fetch regime signal from the detector."""
        try:
            if self._candles_provider is not None:
                candles = await self._candles_provider()
                if not candles:
                    logger.warning("RegimeDetectorAdapter: no candles from provider")
                    return None
                result = self._detector.detect(candles)
            elif self._last_result is not None:
                result = self._last_result
            else:
                logger.warning("RegimeDetectorAdapter: no candles provider and no cached result")
                return None

            self._last_result = result

            # Map regime to direction
            regime_str = result.regime.value if hasattr(result.regime, "value") else str(result.regime)
            if regime_str == "trending_up":
                direction = SignalDirection.BULLISH
            elif regime_str == "trending_down":
                direction = SignalDirection.BEARISH
            else:
                direction = SignalDirection.NEUTRAL

            # Clamp confidence to [0.0, 1.0]
            strength = max(0.0, min(1.0, float(result.confidence)))

            return NormalizedSignal(
                source=self.source_id,
                direction=direction,
                strength=strength,
                timeframe="1h",
                timestamp=int(time.time()),
                raw_data={
                    "regime": regime_str,
                    "confidence": result.confidence,
                    "features": result.features,
                },
            )
        except Exception as e:
            logger.error("RegimeDetectorAdapter fetch failed: %s", e)
            return None

    def update_result(self, result) -> None:
        """Update cached result from external detection call."""
        self._last_result = result


# ─── Bottom Detector Multi Adapter ────────────────────────────────────────────


class BottomDetectorMultiAdapter:
    """Reads from logs/bottom_detector_state.json.

    Converts the multi-signal bottom detector state into a NormalizedSignal:
    - is_buy_active=True → bullish (buy opportunity detected)
    - is_buy_active=False → neutral
    - strength = confluence_score (0.0-1.0)
    """

    source_id: str = "bottom_detector_multi"

    def __init__(self, state_path: Optional[Path] = None):
        """Initialize with path to state file.

        Parameters
        ----------
        state_path : Path, optional
            Path to bottom_detector_state.json.
            Defaults to logs/bottom_detector_state.json.
        """
        self._state_path = state_path or Path("logs/bottom_detector_state.json")

    async def fetch(self) -> Optional[NormalizedSignal]:
        """Read bottom detector state file and normalize."""
        try:
            if not self._state_path.exists():
                logger.warning(
                    "BottomDetectorMultiAdapter: state file not found at %s",
                    self._state_path,
                )
                return None

            with self._state_path.open("r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict):
                logger.warning("BottomDetectorMultiAdapter: invalid state format")
                return None

            is_buy_active = bool(data.get("is_buy_active", False))
            confluence_score = float(data.get("confluence_score", 0.0))
            last_eval_ts = data.get("last_eval_timestamp")

            # Determine direction
            if is_buy_active:
                direction = SignalDirection.BULLISH
            else:
                direction = SignalDirection.NEUTRAL

            # Clamp strength to [0.0, 1.0]
            strength = max(0.0, min(1.0, confluence_score))

            # Use last_eval_timestamp if available, otherwise current time
            timestamp = int(last_eval_ts) if last_eval_ts else int(time.time())

            return NormalizedSignal(
                source=self.source_id,
                direction=direction,
                strength=strength,
                timeframe="1h",
                timestamp=timestamp,
                raw_data={
                    "is_buy_active": is_buy_active,
                    "confluence_score": confluence_score,
                    "signal_active": data.get("signal_active", {}),
                },
            )
        except (json.JSONDecodeError, OSError) as e:
            logger.error("BottomDetectorMultiAdapter fetch failed: %s", e)
            return None
        except Exception as e:
            logger.error("BottomDetectorMultiAdapter unexpected error: %s", e)
            return None


# ─── Bottom Detector Macro Adapter ────────────────────────────────────────────


class BottomDetectorMacroAdapter:
    """Reads from logs/macro_bottom_state_{symbol}.json.

    Converts the macro bottom detector state into a NormalizedSignal:
    - is_macro_bottom=True → bullish (macro bottom detected)
    - is_macro_bottom=False → neutral
    - strength = score (0.0-1.0)
    """

    source_id: str = "bottom_detector_macro"

    def __init__(self, state_path: Optional[Path] = None, symbol: str = "eth"):
        """Initialize with path to macro state file.

        Parameters
        ----------
        state_path : Path, optional
            Explicit path to the macro bottom state JSON file.
            If None, defaults to logs/macro_bottom_state_{symbol}.json.
        symbol : str
            Asset symbol (used to construct default path).
        """
        if state_path is not None:
            self._state_path = state_path
        else:
            self._state_path = Path(f"logs/macro_bottom_state_{symbol.lower()}.json")

    async def fetch(self) -> Optional[NormalizedSignal]:
        """Read macro bottom state file and normalize."""
        try:
            if not self._state_path.exists():
                logger.warning(
                    "BottomDetectorMacroAdapter: state file not found at %s",
                    self._state_path,
                )
                return None

            with self._state_path.open("r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict):
                logger.warning("BottomDetectorMacroAdapter: invalid state format")
                return None

            is_macro_bottom = bool(data.get("is_macro_bottom", False))
            score = float(data.get("score", 0.0))
            last_eval_ts = data.get("last_eval_ts")

            # Determine direction
            if is_macro_bottom:
                direction = SignalDirection.BULLISH
            else:
                direction = SignalDirection.NEUTRAL

            # Clamp strength to [0.0, 1.0]
            strength = max(0.0, min(1.0, score))

            # Use last_eval_ts if available, otherwise current time
            timestamp = int(last_eval_ts) if last_eval_ts else int(time.time())

            return NormalizedSignal(
                source=self.source_id,
                direction=direction,
                strength=strength,
                timeframe="4h",
                timestamp=timestamp,
                raw_data={
                    "is_macro_bottom": is_macro_bottom,
                    "score": score,
                    "signal_available": data.get("signal_available", {}),
                    "signal_strengths": data.get("signal_strengths", {}),
                },
            )
        except (json.JSONDecodeError, OSError) as e:
            logger.error("BottomDetectorMacroAdapter fetch failed: %s", e)
            return None
        except Exception as e:
            logger.error("BottomDetectorMacroAdapter unexpected error: %s", e)
            return None


# ─── RSI Divergence Adapter ───────────────────────────────────────────────────


class RSIDivergenceAdapter:
    """Reads from an in-process RSIDivergenceDetector instance.

    Converts divergence signals into NormalizedSignal:
    - bullish divergence → bullish
    - bearish divergence → bearish
    - no signal → neutral
    - strength based on RSI extremity (further from 50 = stronger)
    """

    source_id: str = "rsi_divergence"

    def __init__(self, detector=None, candles_provider=None):
        """Initialize with an RSIDivergenceDetector instance.

        Parameters
        ----------
        detector : RSIDivergenceDetector
            The RSI divergence detector instance.
        candles_provider : callable, optional
            Async callable that returns List[Candle] for evaluation.
        """
        self._detector = detector
        self._candles_provider = candles_provider
        self._last_result = None

    async def fetch(self) -> Optional[NormalizedSignal]:
        """Fetch RSI divergence signal."""
        try:
            if self._detector is not None and self._candles_provider is not None:
                candles = await self._candles_provider()
                if not candles:
                    logger.warning("RSIDivergenceAdapter: no candles from provider")
                    return None
                result = self._detector.evaluate(candles)
            elif self._last_result is not None:
                result = self._last_result
            else:
                logger.warning("RSIDivergenceAdapter: no detector/provider and no cached result")
                return None

            self._last_result = result

            if result.status != "ok":
                return NormalizedSignal(
                    source=self.source_id,
                    direction=SignalDirection.NEUTRAL,
                    strength=0.0,
                    timeframe="1h",
                    timestamp=int(time.time()),
                    raw_data={"status": result.status, "error": result.error_message},
                    available=False,
                )

            # Determine direction and strength from signal
            if result.signal is not None:
                if result.signal.signal_type == "bullish":
                    direction = SignalDirection.BULLISH
                elif result.signal.signal_type == "bearish":
                    direction = SignalDirection.BEARISH
                else:
                    direction = SignalDirection.NEUTRAL

                # Strength based on RSI extremity: how far from 50
                # RSI near 30 (bullish) or 70 (bearish) = stronger signal
                rsi_val = result.rsi_current or 50.0
                rsi_extremity = abs(rsi_val - 50.0) / 50.0  # 0.0 to 1.0
                strength = max(0.0, min(1.0, rsi_extremity))
            else:
                direction = SignalDirection.NEUTRAL
                strength = 0.0

            return NormalizedSignal(
                source=self.source_id,
                direction=direction,
                strength=strength,
                timeframe="1h",
                timestamp=int(time.time()),
                raw_data={
                    "signal_type": result.signal.signal_type if result.signal else None,
                    "rsi_current": result.rsi_current,
                    "pivot_highs_count": result.pivot_highs_count,
                    "pivot_lows_count": result.pivot_lows_count,
                },
            )
        except Exception as e:
            logger.error("RSIDivergenceAdapter fetch failed: %s", e)
            return None

    def update_result(self, result) -> None:
        """Update cached result from external evaluation call."""
        self._last_result = result


# ─── ML Classifier Adapter ────────────────────────────────────────────────────


class MLClassifierAdapter:
    """Reads from an in-process MLRegimeClassifier instance.

    Converts ML predictions into NormalizedSignal:
    - trending_up → bullish
    - trending_down → bearish
    - volatile / sideways → neutral
    - strength = prediction confidence (0.0-1.0)
    """

    source_id: str = "ml_classifier"

    def __init__(self, classifier=None, candles_provider=None):
        """Initialize with an MLRegimeClassifier instance.

        Parameters
        ----------
        classifier : MLRegimeClassifier
            The ML regime classifier instance.
        candles_provider : callable, optional
            Async callable that returns List[Candle] for prediction.
        """
        self._classifier = classifier
        self._candles_provider = candles_provider
        self._last_prediction = None

    async def fetch(self) -> Optional[NormalizedSignal]:
        """Fetch ML classifier prediction."""
        try:
            if self._classifier is not None and self._candles_provider is not None:
                candles = await self._candles_provider()
                if not candles:
                    logger.warning("MLClassifierAdapter: no candles from provider")
                    return None
                prediction = self._classifier.predict(candles)
            elif self._classifier is not None and self._last_prediction is None:
                # Classifier exists but no candles provider — can't predict
                logger.warning("MLClassifierAdapter: no candles provider")
                return None
            elif self._last_prediction is not None:
                prediction = self._last_prediction
            else:
                logger.warning("MLClassifierAdapter: no classifier and no cached prediction")
                return None

            if prediction is None:
                # Model not trained or prediction failed
                return NormalizedSignal(
                    source=self.source_id,
                    direction=SignalDirection.NEUTRAL,
                    strength=0.0,
                    timeframe="1h",
                    timestamp=int(time.time()),
                    raw_data={"error": "model_not_trained"},
                    available=False,
                )

            self._last_prediction = prediction

            # Map regime to direction
            regime = prediction.regime
            if regime == "trending_up":
                direction = SignalDirection.BULLISH
            elif regime == "trending_down":
                direction = SignalDirection.BEARISH
            else:
                direction = SignalDirection.NEUTRAL

            # Clamp confidence to [0.0, 1.0]
            strength = max(0.0, min(1.0, float(prediction.confidence)))

            return NormalizedSignal(
                source=self.source_id,
                direction=direction,
                strength=strength,
                timeframe="1h",
                timestamp=int(time.time()),
                raw_data={
                    "regime": regime,
                    "confidence": prediction.confidence,
                    "probabilities": prediction.probabilities,
                },
            )
        except Exception as e:
            logger.error("MLClassifierAdapter fetch failed: %s", e)
            return None

    def update_prediction(self, prediction) -> None:
        """Update cached prediction from external predict call."""
        self._last_prediction = prediction


# ─── Price Action Adapter ─────────────────────────────────────────────────────


class PriceActionAdapter:
    """Computes price action signals from candle data.

    Analyzes recent candles to determine market direction using:
    - Short-term momentum (EMA crossover)
    - Candle pattern analysis (body size, wicks)
    - Support/resistance proximity

    Direction:
    - Strong upward momentum → bullish
    - Strong downward momentum → bearish
    - Mixed/weak signals → neutral

    Strength is based on the magnitude of the momentum signal.
    """

    source_id: str = "price_action"

    def __init__(self, candles_provider=None, lookback: int = 50):
        """Initialize with a candle data provider.

        Parameters
        ----------
        candles_provider : callable, optional
            Async callable that returns List[Candle].
        lookback : int
            Number of candles to analyze (default 50).
        """
        self._candles_provider = candles_provider
        self._lookback = lookback

    async def fetch(self) -> Optional[NormalizedSignal]:
        """Compute price action signal from candle data."""
        try:
            if self._candles_provider is None:
                logger.warning("PriceActionAdapter: no candles provider")
                return None

            candles = await self._candles_provider()
            if not candles or len(candles) < 20:
                logger.warning(
                    "PriceActionAdapter: insufficient candles (%d)",
                    len(candles) if candles else 0,
                )
                return None

            # Use the most recent N candles
            recent = candles[-self._lookback:] if len(candles) >= self._lookback else candles

            closes = np.array([c.close for c in recent], dtype=float)
            highs = np.array([c.high for c in recent], dtype=float)
            lows = np.array([c.low for c in recent], dtype=float)

            # ── Signal 1: EMA crossover momentum ──────────────────────
            ema_fast = self._ema(closes, 10)
            ema_slow = self._ema(closes, 25)
            ema_diff = (ema_fast - ema_slow) / closes[-1] * 100  # as percentage

            # ── Signal 2: Recent price momentum (last 10 bars) ────────
            if len(closes) >= 10:
                momentum = (closes[-1] - closes[-10]) / closes[-10] * 100
            else:
                momentum = 0.0

            # ── Signal 3: Candle body analysis (last 5 bars) ──────────
            last_5_closes = closes[-5:]
            last_5_opens = np.array([c.open for c in recent[-5:]], dtype=float)
            body_direction = np.mean(last_5_closes - last_5_opens)
            avg_close = np.mean(last_5_closes)
            body_signal = body_direction / avg_close * 100 if avg_close > 0 else 0.0

            # ── Composite price action score ──────────────────────────
            # Weighted combination of signals
            composite = (
                ema_diff * 0.4
                + momentum * 0.35
                + body_signal * 0.25
            )

            # Determine direction and strength
            if composite > 0.3:
                direction = SignalDirection.BULLISH
            elif composite < -0.3:
                direction = SignalDirection.BEARISH
            else:
                direction = SignalDirection.NEUTRAL

            # Strength: normalize composite magnitude to [0.0, 1.0]
            # Use a sigmoid-like scaling: values beyond ±3% map to ~1.0
            raw_strength = abs(composite) / 3.0
            strength = max(0.0, min(1.0, raw_strength))

            # Determine timeframe from candle spacing
            timeframe = self._infer_timeframe(recent)

            return NormalizedSignal(
                source=self.source_id,
                direction=direction,
                strength=strength,
                timeframe=timeframe,
                timestamp=int(time.time()),
                raw_data={
                    "ema_diff_pct": float(ema_diff),
                    "momentum_pct": float(momentum),
                    "body_signal_pct": float(body_signal),
                    "composite": float(composite),
                    "last_close": float(closes[-1]),
                },
            )
        except Exception as e:
            logger.error("PriceActionAdapter fetch failed: %s", e)
            return None

    @staticmethod
    def _ema(data: np.ndarray, period: int) -> float:
        """Compute the last EMA value for the given period."""
        if len(data) < period:
            return float(data[-1])
        k = 2.0 / (period + 1)
        ema_val = float(np.mean(data[:period]))
        for val in data[period:]:
            ema_val = float(val) * k + ema_val * (1 - k)
        return ema_val

    @staticmethod
    def _infer_timeframe(candles: List[Candle]) -> str:
        """Infer timeframe from candle timestamp spacing."""
        if len(candles) < 2:
            return "1h"
        # Use median spacing between consecutive candles
        spacings = [candles[i + 1].ts - candles[i].ts for i in range(min(10, len(candles) - 1))]
        median_spacing = sorted(spacings)[len(spacings) // 2]

        if median_spacing <= 360:  # ~5 min
            return "5m"
        elif median_spacing <= 1800:  # ~15 min
            return "15m"
        elif median_spacing <= 5400:  # ~1 hour
            return "1h"
        elif median_spacing <= 21600:  # ~4 hours
            return "4h"
        else:
            return "1d"
