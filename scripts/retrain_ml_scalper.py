#!/usr/bin/env python3
"""Retrain ML Scalper model with class balancing & hyperparameter tuning.

Usage:
    python scripts/retrain_ml_scalper.py --days 400
    python scripts/retrain_ml_scalper.py --binary --prune-features --output logs/ml_scalper_model_v2.pkl
    python scripts/retrain_ml_scalper.py --data-file logs/backtest_data.csv

Improvements over default train():
    - Class balancing (LightGBM class_weight + optional SMOTE)
    - Feature pruning (remove bottom 20% low-importance features)
    - Binary classification option (LONG vs SHORT, drop NEUTRAL)
    - Stratified K-Fold CV instead of simple walk-forward
    - Hyperparameter grid search (small grid)
    - Final evaluation with confusion matrix
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

# Allow imports from repo root
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from src.ml_scalper.config import MLScalpSettings
from src.ml_scalper.features import FEATURE_NAMES, FeatureEngine
from src.ml_scalper.model import CLASS_TO_KEY, MLScalperModel
from src.models import Candle

logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Retrain ML Scalper with improvements")
    p.add_argument(
        "--days", type=int, default=400,
        help="Number of days of historical data to fetch (default: 400)"
    )
    p.add_argument(
        "--interval", type=str, default="1h",
        help="Candle interval: 1h, 5m, 15m (default: 1h)"
    )
    p.add_argument(
        "--data-file", type=str, default=None,
        help="Load candles from CSV instead of fetching (optional)"
    )
    p.add_argument(
        "--output", type=str, default="logs/ml_scalper_model.pkl",
        help="Output path for trained model (default: logs/ml_scalper_model.pkl)"
    )
    p.add_argument(
        "--lookahead", type=int, default=4,
        help="Lookahead bars for label (default: 4)"
    )
    p.add_argument(
        "--min-move", type=float, default=0.50,
        help="Min % move for directional label (default: 0.5)"
    )
    p.add_argument(
        "--binary", action="store_true",
        help="Train binary classifier (LONG vs SHORT). NEUTRAL samples excluded."
    )
    p.add_argument(
        "--prune-features", action="store_true",
        help="Prune bottom 20%% low-importance features after first pass"
    )
    p.add_argument(
        "--smote", action="store_true",
        help="Use SMOTE for oversampling minority classes (requires imbalanced-learn)"
    )
    p.add_argument(
        "--k-folds", type=int, default=5,
        help="Number of stratified CV folds (default: 5)"
    )
    p.add_argument(
        "--debug", action="store_true",
        help="Enable debug logging"
    )
    return p.parse_args()


async def fetch_candles(days: int, interval: str) -> List[Candle]:
    """Fetch historical candles from Binance."""
    from src.ml_scalper_cli import fetch_binance
    candles = await fetch_binance(days=days, interval=interval)
    logger.info("Fetched %d candles (%s) from Binance", len(candles), interval)
    return candles


def load_candles(path: str) -> List[Candle]:
    """Load candles from CSV file."""
    from src.ml_scalper_cli import load_candles_from_csv
    candles = load_candles_from_csv(Path(path))
    logger.info("Loaded %d candles from %s", len(candles), path)
    return candles


def prepare_data(
    candles: List[Candle],
    feature_engine: FeatureEngine,
    lookahead: int,
    min_move_pct: float,
    binary: bool,
) -> tuple[np.ndarray, np.ndarray, List[str]]:
    """Build feature matrix and labels.

    Returns:
        X: feature matrix (n_samples, n_features)
        y: label array
        feature_names: list of feature names
    """
    # Compute features
    features = feature_engine.compute(candles)
    if len(features) < 2000:
        raise ValueError(f"Only {len(features)} feature rows — need >= 2000 for training")

    X = feature_engine.to_matrix(features)
    y = _build_labels(candles, features, lookahead, min_move_pct)

    # Remove rows with no label (end of dataset)
    valid_mask = y >= 0
    X = X[valid_mask]
    y = y[valid_mask]

    if binary:
        # Keep only LONG (0) and SHORT (1), remap SHORT to 1, LONG stays 0
        binary_mask = (y == 0) | (y == 1)
        X = X[binary_mask]
        y = y[binary_mask]
        # Remap: LONG=0, SHORT=1 (keep as is)
        logger.info("Binary mode: %d LONG, %d SHORT", np.sum(y == 0), np.sum(y == 1))

    logger.info("Dataset: X=%s, class dist: %s", X.shape, {
        0: int(np.sum(y == 0)),
        1: int(np.sum(y == 1)),
        2: int(np.sum(y == 2)),
    })

    return X, y, FEATURE_NAMES.copy()


def _build_labels(
    candles: List[Candle],
    features: List,
    lookahead: int,
    min_move_pct: float,
) -> np.ndarray:
    """Build labels aligned with feature rows (same logic as model.py)."""
    ts_to_idx = {c.ts: i for i, c in enumerate(candles)}
    assert len(ts_to_idx) == len(candles), "Duplicate timestamps detected"
    closes = np.array([c.close for c in candles], dtype=float)

    labels = np.full(len(features), -1, dtype=int)

    for fi, frow in enumerate(features):
        candle_idx = ts_to_idx.get(frow.timestamp)
        if candle_idx is None:
            continue
        future_idx = candle_idx + lookahead
        if future_idx >= len(candles):
            continue

        pct_change = (closes[future_idx] - frow.close) / frow.close * 100.0
        if pct_change >= min_move_pct:
            labels[fi] = 0  # LONG
        elif pct_change <= -min_move_pct:
            labels[fi] = 1  # SHORT
        else:
            labels[fi] = 2  # NEUTRAL

    return labels


def prune_low_importance_features(
    X: np.ndarray,
    y: np.ndarray,
    feature_names: List[str],
    threshold_pct: float = 80.0,
) -> tuple[np.ndarray, List[str], List[int]]:
    """Prune bottom (100-threshold_pct)% low importance features.

    Trains a quick model, extracts importance, keeps top threshold_pct%%.
    Default threshold_pct=80 means keep top 80% (drop bottom 20%).

    Returns:
        X_pruned, feature_names_pruned, kept_indices
    """
    try:
        import lightgbm as lgb
    except ImportError:
        logger.warning("lightgbm not installed — skipping feature pruning")
        return X, feature_names, list(range(len(feature_names)))

    logger.info("Running quick model for feature importance pruning...")
    quick_model = lgb.LGBMClassifier(
        n_estimators=200,
        max_depth=5,
        learning_rate=0.05,
        random_state=42,
        verbose=-1,
        n_jobs=-1,
    )
    quick_model.fit(X, y)

    importances = quick_model.feature_importances_
    sorted_idx = np.argsort(importances)[::-1]  # descending

    n_keep = max(1, int(len(importances) * threshold_pct / 100.0))
    keep_idx = sorted(sorted_idx[:n_keep])

    dropped = [feature_names[i] for i in sorted_idx[n_keep:]]
    logger.info("Pruned %d/%d features (%.0f%%): %s",
                len(dropped), len(feature_names),
                (1 - threshold_pct / 100) * 100,
                dropped)

    return X[:, keep_idx], [feature_names[i] for i in keep_idx], list(keep_idx)


def train_model(
    X: np.ndarray,
    y: np.ndarray,
    feature_names: List[str],
    k_folds: int,
    binary: bool,
    smote: bool,
) -> Dict:
    """Train improved model with stratified CV and grid search.

    Returns dict with models, metadata, metrics.
    """
    try:
        import lightgbm as lgb
        from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
        from sklearn.model_selection import StratifiedKFold
    except ImportError as e:
        raise RuntimeError(f"Missing dependency: {e}")

    smote_applied = False
    if smote:
        try:
            from imblearn.over_sampling import SMOTE
            sm = SMOTE(random_state=42, k_neighbors=min(5, int(np.min(np.bincount(y))) - 1))
            X, y = sm.fit_resample(X, y)
            smote_applied = True
            logger.info("SMOTE applied: new shape %s, dist=%s", X.shape, dict(zip(*np.unique(y, return_counts=True))))
        except Exception as e:
            logger.warning("SMOTE failed (%s) — falling back to class_weight", e)

    # Hyperparameter grid (small — 3×2×2 = 12 combos)
    param_grid = {
        "learning_rate": [0.03, 0.05, 0.10],
        "max_depth": [4, 6],
        "num_leaves": [15, 31],
    }

    # Ensemble seeds
    ensemble_seeds = [42, 73, 101]

    # Stratified K-Fold
    skf = StratifiedKFold(n_splits=k_folds, shuffle=True, random_state=42)

    best_f1 = -1.0
    best_params = {}
    fold_scores = []

    # Grid search (use first fold as validation proxy)
    logger.info("Starting hyperparameter grid search (%d combos)...",
                len(param_grid["learning_rate"]) * len(param_grid["max_depth"]) * len(param_grid["num_leaves"]))

    for lr in param_grid["learning_rate"]:
        for md in param_grid["max_depth"]:
            for nl in param_grid["num_leaves"]:
                fold_f1s = []
                for train_idx, val_idx in skf.split(X, y):
                    X_t, X_v = X[train_idx], X[val_idx]
                    y_t, y_v = y[train_idx], y[val_idx]

                    model = lgb.LGBMClassifier(
                        n_estimators=500,
                        max_depth=md,
                        learning_rate=lr,
                        num_leaves=nl,
                        min_child_samples=50,
                        subsample=0.8,
                        colsample_bytree=0.8,
                        reg_alpha=0.3,
                        reg_lambda=0.5,
                        class_weight="balanced",
                        random_state=42,
                        verbose=-1,
                        n_jobs=-1,
                    )
                    model.fit(
                        X_t, y_t,
                        eval_set=[(X_v, y_v)],
                        eval_metric="multi_logloss" if not binary else "binary_logloss",
                        callbacks=[lgb.early_stopping(30, verbose=False)],
                    )
                    y_pred = model.predict(X_v)
                    f1 = f1_score(y_v, y_pred, average="macro", zero_division=0)
                    fold_f1s.append(f1)

                mean_f1 = float(np.mean(fold_f1s))
                if mean_f1 > best_f1:
                    best_f1 = mean_f1
                    best_params = {
                        "learning_rate": lr,
                        "max_depth": md,
                        "num_leaves": nl,
                    }

    logger.info("Best params: %s | Best CV F1 (macro): %.4f", best_params, best_f1)

    # Final ensemble trained on FULL data with best params
    logger.info("Training final ensemble (3 models) on full data...")
    ensemble_models = []
    for seed in ensemble_seeds:
        m = lgb.LGBMClassifier(
            n_estimators=800,
            max_depth=best_params["max_depth"],
            learning_rate=best_params["learning_rate"],
            num_leaves=best_params["num_leaves"],
            min_child_samples=50,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_alpha=0.3,
            reg_lambda=0.5,
            class_weight="balanced",
            random_state=seed,
            verbose=-1,
            n_jobs=-1,
        )
        m.fit(X, y)
        ensemble_models.append(m)

    # Evaluation on a temporal held-out set (last 10%)
    split_idx = int(len(X) * 0.9)
    X_train, X_hold = X[:split_idx], X[split_idx:]
    y_train, y_hold = y[:split_idx], y[split_idx:]

    # Retrain one model on train portion for fair eval
    eval_model = lgb.LGBMClassifier(
        n_estimators=800,
        max_depth=best_params["max_depth"],
        learning_rate=best_params["learning_rate"],
        num_leaves=best_params["num_leaves"],
        min_child_samples=50,
        subsample=0.8,
        colsample_bytree=0.8,
        reg_alpha=0.3,
        reg_lambda=0.5,
        class_weight="balanced",
        random_state=42,
        verbose=-1,
        n_jobs=-1,
    )
    eval_model.fit(X_train, y_train)
    y_pred_hold = eval_model.predict(X_hold)

    hold_acc = float(accuracy_score(y_hold, y_pred_hold))
    hold_f1 = float(f1_score(y_hold, y_pred_hold, average="macro", zero_division=0))
    report = classification_report(y_hold, y_pred_hold, zero_division=0)
    cm = confusion_matrix(y_hold, y_pred_hold)

    logger.info("\n=== HELD-OUT EVALUATION (last 10%%) ===")
    logger.info("Accuracy: %.4f | F1 Macro: %.4f", hold_acc, hold_f1)
    logger.info("\nClassification Report:\n%s", report)
    logger.info("Confusion Matrix:\n%s", cm)

    # Feature importance (from ensemble)
    avg_imp = np.mean([m.feature_importances_ for m in ensemble_models], axis=0)
    importances = {name: float(imp) for name, imp in zip(feature_names, avg_imp)}

    class_dist = dict(zip(*np.unique(y, return_counts=True)))

    metadata = {
        "lookahead_bars": 999,  # placeholder, set by caller
        "min_move_pct": 999,
        "n_folds": k_folds,
        "n_ensemble": len(ensemble_models),
        "samples": len(X),
        "class_distribution": {str(k): int(v) for k, v in class_dist.items()},
        "mean_f1": best_f1,
        "holdout_acc": hold_acc,
        "holdout_f1_macro": hold_f1,
        "best_params": best_params,
        "feature_importance": importances,
        "feature_names": feature_names,
        "binary": binary,
        "smote": smote_applied,
        "pruned": len(feature_names) < len(FEATURE_NAMES),
    }

    return {
        "models": ensemble_models,
        "metadata": metadata,
        "holdout_acc": hold_acc,
        "holdout_f1": hold_f1,
        "best_params": best_params,
    }


def save_model(result: Dict, output_path: str) -> None:
    """Save model to disk."""
    import joblib
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    data = {
        "models": result["models"],
        "trained_at": time.time(),
        "metadata": result["metadata"],
        "feature_names": result["metadata"]["feature_names"],
    }
    joblib.dump(data, output)
    logger.info("Model saved to %s", output)


def backup_old_model(path: str) -> None:
    """Backup existing model before overwrite."""
    p = Path(path)
    if p.exists():
        backup = p.with_suffix('.pkl.bak')
        p.rename(backup)
        logger.info("Backup old model → %s", backup)


async def main() -> None:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    # Load data
    if args.data_file:
        candles = load_candles(args.data_file)
    else:
        candles = await fetch_candles(days=args.days, interval=args.interval)

    logger.info("Total candles: %d", len(candles))

    # Feature engine
    engine = FeatureEngine()

    # Prepare data
    X, y, feature_names = prepare_data(
        candles, engine,
        lookahead=args.lookahead,
        min_move_pct=args.min_move,
        binary=args.binary,
    )

    # Feature pruning (if requested)
    if args.prune_features:
        X, feature_names, _ = prune_low_importance_features(
            X, y, feature_names, threshold_pct=80.0
        )
        engine.feature_names = feature_names  # not strictly needed but kept for reference

    # Train
    result = train_model(
        X, y, feature_names,
        k_folds=args.k_folds,
        binary=args.binary,
        smote=args.smote,
    )

    # Update metadata with training params
    result["metadata"]["lookahead_bars"] = args.lookahead
    result["metadata"]["min_move_pct"] = args.min_move

    # Backup and save
    backup_old_model(args.output)
    save_model(result, args.output)

    # Summary
    logger.info("\n" + "=" * 50)
    logger.info("RETRAIN COMPLETE")
    logger.info("=" * 50)
    logger.info("Output: %s", args.output)
    logger.info("Binary: %s", args.binary)
    logger.info("SMOTE: %s", result["metadata"].get("smote", False))
    logger.info("Best params: %s", result["best_params"])
    logger.info("CV F1 (macro): %.4f", result["metadata"]["mean_f1"])
    logger.info("Holdout F1:    %.4f", result["holdout_f1"])
    logger.info("Holdout Acc:   %.4f", result["holdout_acc"])
    logger.info("Features used: %d", len(feature_names))
    logger.info("=" * 50)

    # Recommendation
    if result["holdout_f1"] >= 0.55:
        logger.info("Model F1 OK (≥0.55). Consider testing in paper mode.")
    elif result["holdout_f1"] >= 0.45:
        logger.info("Model F1 borderline (0.45-0.55). Tighten policy threshold before using.")
    else:
        logger.info("Model F1 still weak (<0.45). Recommended: collect more data or try binary mode.")


if __name__ == "__main__":
    asyncio.run(main())
