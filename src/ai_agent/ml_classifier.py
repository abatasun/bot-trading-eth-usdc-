"""ML Regime Classifier: Random Forest untuk predict regime 24h ke depan.

Cara Kerja (step by step):
==========================

1. TRAINING (offline, dari data historis):
   - Ambil data 1H ETH (4 tahun)
   - Untuk setiap bar, hitung fitur:
     * RSI(14), ADX(14), volatility 24h, slope 48h
     * Volume trend, range ratio, momentum
   - Label setiap bar dengan "apa yang terjadi 24h SETELAHNYA":
     * Harga naik > 3% → label "trending_up"
     * Harga turun > 3% → label "trending_down"
     * Range > 5% tapi close dekat open → label "volatile"
     * Range < 2% → label "sideways"
   - Train Random Forest pada fitur → label

2. PREDICTION (online, setiap tick):
   - Hitung fitur dari 100 bar terakhir
   - Model predict: "24h ke depan kemungkinan regime apa?"
   - Output: regime + probability (confidence)

3. RETRAINING (periodik):
   - Setiap minggu, retrain dengan data terbaru
   - Model disimpan ke file (joblib)
   - Kalau model lama, fallback ke rule-based

Kenapa Random Forest:
- Cepat (predict < 1ms)
- Tidak butuh GPU
- Robust terhadap noise
- Bisa explain (feature importance)
- Tidak mudah overfit kalau tree depth dibatasi
"""

from __future__ import annotations

import logging
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

from src.models import Candle

logger = logging.getLogger("ai_agent.ml")

# Lazy import sklearn (mungkin belum terinstall)
_sklearn_available = None


def _check_sklearn():
    global _sklearn_available
    if _sklearn_available is None:
        try:
            import sklearn  # noqa: F401
            _sklearn_available = True
        except ImportError:
            _sklearn_available = False
    return _sklearn_available


@dataclass
class MLPrediction:
    """Hasil prediksi ML."""
    regime: str  # "trending_up", "trending_down", "volatile", "sideways"
    confidence: float  # 0-1
    probabilities: dict  # {"trending_up": 0.3, "volatile": 0.5, ...}
    feature_importance: dict  # {"rsi": 0.15, "adx": 0.12, ...}


class MLRegimeClassifier:
    """Random Forest classifier untuk predict market regime.

    Penggunaan:
        classifier = MLRegimeClassifier()

        # Train dari data historis
        classifier.train(candles_1h_4y)

        # Predict regime saat ini
        prediction = classifier.predict(candles_1h_recent)
        print(prediction.regime)  # "volatile"
        print(prediction.confidence)  # 0.72
    """

    FEATURE_NAMES = [
        "rsi_14",
        "adx_14",
        "volatility_24h",
        "slope_48h",
        "volume_trend",
        "range_ratio",
        "momentum_12h",
        "momentum_48h",
        "ema_cross",  # EMA20 vs EMA50 distance
        "high_low_ratio",  # (high-low)/close average
    ]

    LABELS = ["trending_up", "trending_down", "volatile", "sideways"]

    def __init__(self, model_path: Optional[Path] = None):
        self.model = None
        self.model_path = model_path or Path("logs/ml_regime_model.pkl")
        self._load_model()

    def _load_model(self):
        """Load model dari file kalau ada."""
        if self.model_path.exists():
            try:
                with open(self.model_path, "rb") as f:
                    self.model = pickle.load(f)
                logger.info("ML model loaded from %s", self.model_path)
            except Exception as e:
                logger.warning("Failed to load ML model: %s", e)
                self.model = None

    def is_trained(self) -> bool:
        return self.model is not None

    def train(self, candles: List[Candle], *, lookahead_bars: int = 24) -> dict:
        """Train model dari data historis.

        Args:
            candles: minimal 2000 bar 1H
            lookahead_bars: berapa bar ke depan untuk label (24 = 24 jam)

        Returns:
            dict dengan training metrics (accuracy, feature importance)
        """
        if not _check_sklearn():
            return {"error": "scikit-learn not installed. Run: pip install scikit-learn"}

        from sklearn.ensemble import RandomForestClassifier
        from sklearn.model_selection import train_test_split
        from sklearn.metrics import classification_report, accuracy_score

        if len(candles) < 2000:
            return {"error": f"Need >= 2000 bars, got {len(candles)}"}

        # Extract features dan labels
        X, y = self._build_dataset(candles, lookahead_bars)
        if len(X) < 500:
            return {"error": f"Dataset too small after feature extraction: {len(X)}"}

        # Split train/test (80/20, chronological)
        split_idx = int(len(X) * 0.8)
        X_train, X_test = X[:split_idx], X[split_idx:]
        y_train, y_test = y[:split_idx], y[split_idx:]

        # Train Random Forest
        rf = RandomForestClassifier(
            n_estimators=100,
            max_depth=8,  # Limit depth untuk hindari overfit
            min_samples_leaf=20,
            random_state=42,
            n_jobs=-1,
        )
        rf.fit(X_train, y_train)

        # Evaluate
        y_pred = rf.predict(X_test)
        accuracy = accuracy_score(y_test, y_pred)
        report = classification_report(y_test, y_pred, output_dict=True, zero_division=0)

        # Feature importance
        importances = dict(zip(self.FEATURE_NAMES, rf.feature_importances_))

        # Save model
        self.model = rf
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.model_path, "wb") as f:
            pickle.dump(rf, f)
        logger.info("ML model trained and saved. Accuracy: %.1f%%", accuracy * 100)

        return {
            "accuracy": accuracy,
            "samples_train": len(X_train),
            "samples_test": len(X_test),
            "feature_importance": importances,
            "class_report": report,
        }

    def predict(self, candles: List[Candle]) -> Optional[MLPrediction]:
        """Predict regime dari candle terbaru."""
        if self.model is None:
            return None
        if not _check_sklearn():
            return None

        features = self._extract_features(candles)
        if features is None:
            return None

        X = np.array([features])
        proba = self.model.predict_proba(X)[0]
        classes = self.model.classes_
        pred_idx = np.argmax(proba)
        regime = classes[pred_idx]
        confidence = float(proba[pred_idx])

        probabilities = dict(zip(classes, [float(p) for p in proba]))
        importances = dict(zip(self.FEATURE_NAMES, self.model.feature_importances_))

        return MLPrediction(
            regime=regime,
            confidence=confidence,
            probabilities=probabilities,
            feature_importance=importances,
        )

    def _build_dataset(
        self, candles: List[Candle], lookahead: int
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Build feature matrix X dan label vector y."""
        closes = np.array([c.close for c in candles], dtype=float)
        highs = np.array([c.high for c in candles], dtype=float)
        lows = np.array([c.low for c in candles], dtype=float)
        volumes = np.array([c.volume for c in candles], dtype=float)

        X_list = []
        y_list = []

        # Start dari bar 100 (butuh lookback) sampai len-lookahead (butuh future label)
        for i in range(100, len(candles) - lookahead):
            features = self._compute_features_at(closes, highs, lows, volumes, i)
            if features is None:
                continue

            # Label: apa yang terjadi lookahead bars ke depan
            label = self._compute_label(closes, highs, lows, i, lookahead)
            X_list.append(features)
            y_list.append(label)

        return np.array(X_list), np.array(y_list)

    def _extract_features(self, candles: List[Candle]) -> Optional[List[float]]:
        """Extract features dari candle terbaru (untuk prediction)."""
        if len(candles) < 100:
            return None
        closes = np.array([c.close for c in candles], dtype=float)
        highs = np.array([c.high for c in candles], dtype=float)
        lows = np.array([c.low for c in candles], dtype=float)
        volumes = np.array([c.volume for c in candles], dtype=float)
        return self._compute_features_at(closes, highs, lows, volumes, len(candles) - 1)

    def _compute_features_at(
        self, closes, highs, lows, volumes, idx
    ) -> Optional[List[float]]:
        """Compute 10 features pada index tertentu."""
        if idx < 100:
            return None

        c = closes[:idx + 1]
        h = highs[:idx + 1]
        lo = lows[:idx + 1]
        v = volumes[:idx + 1]

        # 1. RSI(14)
        rsi_val = self._rsi(c[-15:], 14)

        # 2. ADX(14) simplified
        adx_val = self._adx_simple(h[-30:], lo[-30:], c[-30:])

        # 3. Volatility 24h (std of returns, annualized)
        rets_24 = np.diff(c[-25:]) / c[-25:-1]
        vol_24h = float(np.std(rets_24)) * np.sqrt(8760) * 100

        # 4. Slope 48h (linear regression)
        x48 = np.arange(min(48, len(c)), dtype=float)
        c48 = c[-len(x48):]
        slope_48 = float(np.polyfit(x48, c48, 1)[0])

        # 5. Volume trend (current vol / avg vol 50 bars)
        vol_avg = float(np.mean(v[-50:])) if len(v) >= 50 else float(np.mean(v))
        vol_trend = float(v[-1] / vol_avg) if vol_avg > 0 else 1.0

        # 6. Range ratio (avg (high-low)/close last 24 bars)
        range_24 = (h[-24:] - lo[-24:]) / c[-24:]
        range_ratio = float(np.mean(range_24)) * 100

        # 7. Momentum 12h
        mom_12 = (float(c[-1]) - float(c[-13])) / float(c[-13]) * 100 if len(c) > 13 else 0

        # 8. Momentum 48h
        mom_48 = (float(c[-1]) - float(c[-49])) / float(c[-49]) * 100 if len(c) > 49 else 0

        # 9. EMA cross (EMA20 - EMA50) / close * 100
        ema20 = self._ema_last(c, 20)
        ema50 = self._ema_last(c, 50)
        ema_cross = (ema20 - ema50) / float(c[-1]) * 100 if c[-1] != 0 else 0

        # 10. High-low ratio average 12 bars
        hl_ratio = float(np.mean((h[-12:] - lo[-12:]) / c[-12:])) * 100

        return [rsi_val, adx_val, vol_24h, slope_48, vol_trend,
                range_ratio, mom_12, mom_48, ema_cross, hl_ratio]

    def _compute_label(self, closes, highs, lows, idx, lookahead) -> str:
        """Label berdasarkan apa yang terjadi lookahead bars ke depan."""
        future_closes = closes[idx + 1:idx + 1 + lookahead]
        future_highs = highs[idx + 1:idx + 1 + lookahead]
        future_lows = lows[idx + 1:idx + 1 + lookahead]

        if len(future_closes) < lookahead:
            return "sideways"

        current = closes[idx]
        final = future_closes[-1]
        high_max = float(np.max(future_highs))
        low_min = float(np.min(future_lows))

        pct_change = (final - current) / current * 100
        range_pct = (high_max - low_min) / current * 100

        # Classification rules
        if pct_change > 3.0:
            return "trending_up"
        elif pct_change < -3.0:
            return "trending_down"
        elif range_pct > 5.0:
            return "volatile"
        else:
            return "sideways"

    @staticmethod
    def _rsi(closes, period=14) -> float:
        if len(closes) < period + 1:
            return 50.0
        deltas = np.diff(closes)
        gains = np.maximum(deltas, 0)
        losses = np.maximum(-deltas, 0)
        avg_gain = float(np.mean(gains[-period:]))
        avg_loss = float(np.mean(losses[-period:]))
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return float(100 - 100 / (1 + rs))

    @staticmethod
    def _adx_simple(highs, lows, closes) -> float:
        n = len(closes)
        if n < 20:
            return 0.0
        tr = np.maximum(
            highs[1:] - lows[1:],
            np.maximum(
                np.abs(highs[1:] - closes[:-1]),
                np.abs(lows[1:] - closes[:-1])
            )
        )
        atr = float(np.mean(tr[-14:]))
        if atr == 0:
            return 0.0
        pdm = np.maximum(highs[1:] - highs[:-1], 0)
        ndm = np.maximum(lows[:-1] - lows[1:], 0)
        pdi = float(np.mean(pdm[-14:])) / atr * 100
        ndi = float(np.mean(ndm[-14:])) / atr * 100
        denom = pdi + ndi
        if denom == 0:
            return 0.0
        return float(abs(pdi - ndi) / denom * 100)

    @staticmethod
    def _ema_last(series, period) -> float:
        if len(series) < period:
            return float(series[-1])
        k = 2.0 / (period + 1)
        ema = float(np.mean(series[-period:]))
        # Just use last few bars for approximation
        for val in series[-period:]:
            ema = float(val) * k + ema * (1 - k)
        return ema
