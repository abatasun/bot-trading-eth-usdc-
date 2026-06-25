"""Train ML Regime Classifier dari data historis ETH 1H.

Jalankan:
    .venv\Scripts\python.exe scripts\train_ml_regime.py

Output:
- Model disimpan ke logs/ml_regime_model.pkl
- Print accuracy, feature importance, classification report
- Test prediction pada data terbaru
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.ai_agent.ml_classifier import MLRegimeClassifier
from src.models import Candle


def _load_csv(path: str) -> List[Candle]:
    out: List[Candle] = []
    with open(path, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                out.append(Candle(
                    ts=int(float(row["ts"])),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                ))
            except (KeyError, ValueError):
                continue
    out.sort(key=lambda c: c.ts)
    seen = set()
    dedup = []
    for c in out:
        if c.ts not in seen:
            seen.add(c.ts)
            dedup.append(c)
    return dedup


def main():
    print("=" * 60)
    print("  ML REGIME CLASSIFIER - TRAINING")
    print("=" * 60)
    print()

    # Load data
    print("Loading ETH 1H data (4 tahun)...", flush=True)
    candles = _load_csv("logs/data/eth_1h_4y.csv")
    print(f"  {len(candles)} bars loaded")
    print(f"  Range: ${candles[0].close:.0f} -> ${candles[-1].close:.0f}")
    print()

    # Train
    print("Training Random Forest...", flush=True)
    classifier = MLRegimeClassifier()
    result = classifier.train(candles, lookahead_bars=24)

    if "error" in result:
        print(f"  ERROR: {result['error']}")
        return

    print(f"  Accuracy: {result['accuracy']*100:.1f}%")
    print(f"  Train samples: {result['samples_train']}")
    print(f"  Test samples: {result['samples_test']}")
    print()

    # Feature importance
    print("  Feature Importance (top 10):")
    fi = sorted(result['feature_importance'].items(), key=lambda x: -x[1])
    for name, imp in fi:
        bar = "#" * int(imp * 50)
        print(f"    {name:<20} {imp:.3f} {bar}")
    print()

    # Class distribution
    print("  Per-class metrics (test set):")
    report = result['class_report']
    for cls in ["trending_up", "trending_down", "volatile", "sideways"]:
        if cls in report:
            r = report[cls]
            print(f"    {cls:<16} precision={r['precision']:.2f} recall={r['recall']:.2f} f1={r['f1-score']:.2f} support={r['support']}")
    print()

    # Test prediction pada data terbaru
    print("-" * 60)
    print("  PREDICTION TEST (data terbaru)")
    print("-" * 60)
    recent = candles[-200:]
    pred = classifier.predict(recent)
    if pred:
        print(f"  Predicted regime: {pred.regime}")
        print(f"  Confidence: {pred.confidence:.0%}")
        print(f"  Probabilities:")
        for cls, prob in sorted(pred.probabilities.items(), key=lambda x: -x[1]):
            bar = "#" * int(prob * 30)
            print(f"    {cls:<16} {prob:.0%} {bar}")
    else:
        print("  Prediction failed")

    print()
    print(f"  Model saved: {classifier.model_path}")
    print()
    print("=" * 60)
    print("  CARA PAKAI:")
    print("  1. Model otomatis di-load saat demo_ai_agent.py dijalankan")
    print("  2. Retrain tiap minggu dengan data baru")
    print("  3. Accuracy > 40% = berguna (random = 25% untuk 4 class)")
    print("=" * 60)


if __name__ == "__main__":
    main()
