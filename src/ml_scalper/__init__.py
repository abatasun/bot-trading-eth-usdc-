"""ML Scalper: Machine Learning-based scalping strategy.

Konsep:
- Train LightGBM model pada fitur 5m candle
- Predict P(price up >0.3% dalam 15-30 menit) → BUY
- Predict P(price down >0.3% dalam 15-30 menit) → SELL
- Confidence threshold: hanya trade kalau confidence > threshold
- Cost-aware: skip kalau expected edge < 2x fee+slippage
- Walk-forward validation untuk avoid overfit
- Retrain weekly dari data terbaru

Architecture:
- features.py — feature engineering pipeline (20+ features)
- model.py — LightGBM train/predict/save/load
- policy.py — trading logic (threshold, sizing, cooldown)
- runner.py — tick loop (5m aligned)
- backtest.py — walk-forward backtest
- state_store.py — state persistence
"""

from src.ml_scalper.features import FeatureEngine
from src.ml_scalper.model import MLScalperModel, MLPrediction
from src.ml_scalper.policy import MLScalpPolicy, MLScalpDecision, MLScalpAction, MarketContext

__all__ = [
    "FeatureEngine",
    "MLScalperModel",
    "MLPrediction",
    "MLScalpPolicy",
    "MLScalpDecision",
    "MLScalpAction",
    "MarketContext",
]
