"""LightGBM model for ML Scalper: train, predict, save, load.

3-class classifier:
- LONG (0): price rises >= min_move_pct within lookahead_bars
- SHORT (1): price drops >= min_move_pct within lookahead_bars
- NEUTRAL (2): price does not move enough in either direction
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import joblib
import numpy as np
import pandas as pd

from src.ml_scalper.features import FEATURE_NAMES, FeatureEngine, FeatureRow
from src.models import Candle

logger = logging.getLogger("ml_scalper.model")

LABELS = ["LONG", "SHORT", "NEUTRAL"]

CLASS_TO_KEY = {0: "long", 1: "short", 2: "neutral"}
KEY_TO_CLASS = {"long": 0, "short": 1, "neutral": 2}


@dataclass
class MLPrediction:
    """Prediction result from the model."""
    signal: str = "NEUTRAL"  # "LONG", "SHORT", or "NEUTRAL"
    confidence: float = 0.0
    probabilities: Dict[str, float] = field(default_factory=dict)
    timestamp: int = 0
    close: float = 0.0


@dataclass
class TrainResult:
    """Result of model training."""
    accuracy: float = 0.0
    f1_macro: float = 0.0
    samples_train: int = 0
    samples_test: int = 0
    class_distribution: Dict[str, int] = field(default_factory=dict)
    feature_importance: Dict[str, float] = field(default_factory=dict)
    walk_forward_scores: List[float] = field(default_factory=list)
    error: str = ""


class MLScalperModel:
    """LightGBM classifier for scalp signal prediction.

    Usage:
        model = MLScalperModel()
        result = model.train(candles_5m, lookahead=6, min_move_pct=0.3)
        prediction = model.predict(feature_row)
    """

    ENSEMBLE_SEEDS = [42, 73, 101]

    def __init__(
        self,
        model_path: Optional[Path] = None,
        feature_engine: Optional[FeatureEngine] = None,
    ):
        self.models: List = []
        self.model_path = model_path or Path("logs/ml_scalper_model.pkl")
        self.feature_engine = feature_engine or FeatureEngine()
        self.trained_at: Optional[float] = None
        self.metadata: Dict = {}
        self._feature_names: List[str] = FEATURE_NAMES.copy()
        self._load_model()

    @property
    def model(self):
        return self.models[0] if self.models else None

    def is_trained(self) -> bool:
        return len(self.models) > 0

    def _load_model(self) -> None:
        """Load model from disk if exists."""
        if self.model_path.exists():
            try:
                data = joblib.load(self.model_path)
                loaded = data.get("models", [data.get("model")])
                self.models = [m for m in loaded if m is not None]
                self.trained_at = data.get("trained_at")
                self.metadata = data.get("metadata", {})
                # Load saved feature names (from retrain script with pruning)
                saved_names = data.get("feature_names")
                if saved_names and isinstance(saved_names, list) and len(saved_names) <= len(FEATURE_NAMES):
                    self._feature_names = saved_names
                logger.info(
                    "ML Scalper model loaded from %s (%d models, trained: %s)",
                    self.model_path, len(self.models),
                    time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.trained_at))
                    if self.trained_at else "unknown",
                )
            except Exception as e:
                logger.warning("Failed to load ML model: %s", e)
                self.models = []
        else:
            self._feature_names = FEATURE_NAMES.copy()

    def save_model(self) -> None:
        """Save model to disk."""
        if not self.models or self.model_path is None:
            return
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "models": self.models,
            "trained_at": self.trained_at,
            "metadata": self.metadata,
            "feature_names": FEATURE_NAMES,
        }
        joblib.dump(data, self.model_path)
        logger.info("ML Scalper ensemble saved to %s (%d models)", self.model_path, len(self.models))

    def train(
        self,
        candles: List[Candle],
        *,
        lookahead_bars: int = 4,
        min_move_pct: float = 0.50,
        n_folds: int = 5,
    ) -> TrainResult:
        """Train ensemble model using walk-forward cross-validation.

        Args:
            candles: 1h OHLCV data (minimum ~5000 bars for meaningful training)
            lookahead_bars: how many bars ahead to look for label
            min_move_pct: minimum % move to classify as LONG or SHORT
            n_folds: number of walk-forward folds

        Returns:
            TrainResult with metrics
        """
        try:
            import lightgbm as lgb
            from sklearn.metrics import accuracy_score, f1_score
        except ImportError as e:
            return TrainResult(error=f"Missing dependency: {e}")

        # Build features and labels
        features = self.feature_engine.compute(candles)
        if len(features) < 2000:
            return TrainResult(
                error=f"Insufficient data: {len(features)} feature rows (need >= 2000)"
            )

        X = self.feature_engine.to_matrix(features)
        y = self._build_labels(candles, features, lookahead_bars, min_move_pct)

        if len(X) != len(y):
            return TrainResult(error="Feature/label length mismatch")

        # Remove rows where label couldn't be computed (end of dataset)
        valid_mask = y >= 0
        X = X[valid_mask]
        y = y[valid_mask]

        if len(X) < 2000:
            return TrainResult(
                error=f"Insufficient labeled data: {len(X)} rows (need >= 2000)"
            )

        # Class distribution
        n_long = int(np.sum(y == 0))
        n_short = int(np.sum(y == 1))
        n_neutral = len(y) - n_long - n_short
        class_dist = {"LONG": n_long, "SHORT": n_short, "NEUTRAL": n_neutral}
        logger.info(
            "Class distribution: LONG=%d SHORT=%d NEUTRAL=%d",
            n_long, n_short, n_neutral,
        )

        # Walk-forward cross-validation
        # Reserve the last fold as a clean held-out test set — never touched
        # during training or validation, used only for final honest evaluation.
        #
        # Layout (n_folds=5, fold_size=N):
        #   [0..N)      warmup / initial train
        #   [N..2N)     fold 1 test
        #   [2N..3N)    fold 2 test
        #   [3N..4N)    fold 3 test
        #   [4N..5N)    fold 4 test  (last WF fold)
        #   [5N..end)   held-out final eval (never seen during WF)
        #
        # Ensemble is trained on [0..5N) and evaluated on [5N..end).
        fold_size = len(X) // (n_folds + 2)  # +2: 1 warmup + 1 held-out
        held_out_start = fold_size * (n_folds + 1)

        wf_scores = []
        fold_models = []

        for fold in range(n_folds):
            # train: all data before this fold's test window
            train_end = fold_size * (fold + 2)
            test_start = train_end
            test_end = min(test_start + fold_size, held_out_start)

            if test_end <= test_start or train_end > held_out_start:
                break

            X_train, y_train = X[:train_end], y[:train_end]
            X_test, y_test = X[test_start:test_end], y[test_start:test_end]

            if len(X_test) < 50:
                break

            # Compute class weights for imbalanced data
            classes, counts = np.unique(y_train, return_counts=True)
            total = len(y_train)
            weights = {int(c): total / (len(classes) * cnt) for c, cnt in zip(classes, counts)}
            sample_weights = np.array([weights.get(int(yi), 1.0) for yi in y_train])

            # Train LightGBM with early stopping on held-out fold
            model = lgb.LGBMClassifier(
                n_estimators=500,
                max_depth=5,
                learning_rate=0.03,
                num_leaves=20,
                min_child_samples=100,
                subsample=0.7,
                colsample_bytree=0.7,
                reg_alpha=0.5,
                reg_lambda=0.5,
                random_state=42 + fold,
                verbose=-1,
                n_jobs=-1,
            )
            model.fit(
                X_train, y_train, sample_weight=sample_weights,
                eval_set=[(X_test, y_test)],
                eval_metric="multi_logloss",
                callbacks=[lgb.early_stopping(20), lgb.log_evaluation(0)],
            )

            # Evaluate on this fold's test set
            y_pred = model.predict(X_test)
            acc = accuracy_score(y_test, y_pred)
            f1 = f1_score(y_test, y_pred, average="macro", zero_division=0)
            wf_scores.append(f1)
            fold_models.append(model)

            logger.info(
                "Fold %d/%d: acc=%.3f f1=%.3f (train=%d test=%d)",
                fold + 1, n_folds, acc, f1, len(X_train), len(X_test),
            )

        if not fold_models:
            return TrainResult(error="No valid fold produced a model")

        # Train final ensemble on all data EXCEPT the held-out set
        # This prevents any data leakage into the final evaluation.
        X_final_train = X[:held_out_start]
        y_final_train = y[:held_out_start]

        classes_f, counts_f = np.unique(y_final_train, return_counts=True)
        total_f = len(y_final_train)
        weights_f = {int(c): total_f / (len(classes_f) * cnt) for c, cnt in zip(classes_f, counts_f)}
        sw_final = np.array([weights_f.get(int(yi), 1.0) for yi in y_final_train])

        ensemble_models = []
        for seed in self.ENSEMBLE_SEEDS:
            m = lgb.LGBMClassifier(
                n_estimators=500,
                max_depth=5,
                learning_rate=0.03,
                num_leaves=20,
                min_child_samples=100,
                subsample=0.7,
                colsample_bytree=0.7,
                reg_alpha=0.5,
                reg_lambda=0.5,
                random_state=seed,
                verbose=-1,
                n_jobs=-1,
            )
            m.fit(X_final_train, y_final_train, sample_weight=sw_final)
            ensemble_models.append(m)

        self.models = ensemble_models
        self.trained_at = time.time()

        # Feature importance (average across ensemble)
        avg_imp = np.mean(
            [m.feature_importances_ for m in ensemble_models], axis=0
        )
        importances = dict(zip(FEATURE_NAMES, avg_imp.tolist()))

        self.metadata = {
            "lookahead_bars": lookahead_bars,
            "min_move_pct": min_move_pct,
            "n_folds": n_folds,
            "n_ensemble": len(ensemble_models),
            "samples": len(X),
            "class_distribution": class_dist,
            "mean_f1": float(np.mean(wf_scores)),
        }

        # Save
        self.save_model()

        # Final honest evaluation on the held-out set (never seen during training)
        X_eval = X[held_out_start:]
        y_eval = y[held_out_start:]
        if len(X_eval) >= 50:
            y_pred_final = self._ensemble_predict_class(X_eval)
            final_acc = float(accuracy_score(y_eval, y_pred_final))
            final_f1 = float(f1_score(y_eval, y_pred_final, average="macro", zero_division=0))
            logger.info(
                "Held-out eval (n=%d): acc=%.3f f1=%.3f",
                len(X_eval), final_acc, final_f1,
            )
        else:
            # Not enough held-out data — use mean WF score as proxy
            final_acc = float(np.mean(wf_scores))
            final_f1 = float(np.mean(wf_scores))
            logger.warning(
                "Held-out set too small (%d rows) — using mean WF F1=%.3f as proxy",
                len(X_eval), final_f1,
            )

        return TrainResult(
            accuracy=final_acc,
            f1_macro=final_f1,
            samples_train=held_out_start,
            samples_test=len(X_eval),
            class_distribution=class_dist,
            feature_importance=importances,
            walk_forward_scores=wf_scores,
        )

    def _ensemble_predict_class(self, X) -> np.ndarray:
        """Ensemble prediction: average probabilities, then argmax."""
        probas = np.mean([m.predict_proba(X) for m in self.models], axis=0)
        return np.argmax(probas, axis=1)

    def predict(self, feature_row: FeatureRow) -> Optional[MLPrediction]:
        if not self.models:
            return None

        # Prepare input with matching feature count
        # If model was trained with pruned features, select only those columns
        if self._feature_names != FEATURE_NAMES:
            X = pd.DataFrame(
                feature_row.values.reshape(1, -1),
                columns=FEATURE_NAMES,
            )[self._feature_names]
        else:
            X = pd.DataFrame(feature_row.values.reshape(1, -1), columns=FEATURE_NAMES)

        # Ensemble: average probabilities across all models
        all_probas = [m.predict_proba(X)[0] for m in self.models]
        proba = np.mean(all_probas, axis=0)
        classes = self.models[0].classes_

        probs: Dict[str, float] = {}
        for cls_idx, cls_val in enumerate(classes):
            key = CLASS_TO_KEY.get(int(cls_val), "neutral")
            probs[key] = float(proba[cls_idx])

        max_key = max(probs, key=probs.get)
        signal_map = {"long": "LONG", "short": "SHORT", "neutral": "NEUTRAL"}
        signal = signal_map.get(max_key, "NEUTRAL")
        confidence = probs[max_key]

        return MLPrediction(
            signal=signal,
            confidence=confidence,
            probabilities=probs,
            timestamp=feature_row.timestamp,
            close=feature_row.close,
        )

    def predict_batch(self, feature_rows: List[FeatureRow]) -> List[MLPrediction]:
        if not self.models or not feature_rows:
            return []

        # Prepare input with matching feature count (pruned model support)
        X_rows = pd.DataFrame([r.values for r in feature_rows], columns=FEATURE_NAMES)
        if self._feature_names != FEATURE_NAMES:
            X_rows = X_rows[self._feature_names]

        # Ensemble: average probabilities
        all_probas = [m.predict_proba(X_rows) for m in self.models]
        probas = np.mean(all_probas, axis=0)
        classes = self.models[0].classes_

        results = []
        for i, row in enumerate(feature_rows):
            proba = probas[i]
            probs: Dict[str, float] = {}
            for cls_idx, cls_val in enumerate(classes):
                key = CLASS_TO_KEY.get(int(cls_val), "neutral")
                probs[key] = float(proba[cls_idx])
            max_key = max(probs, key=probs.get)
            signal_map = {"long": "LONG", "short": "SHORT", "neutral": "NEUTRAL"}
            signal = signal_map.get(max_key, "NEUTRAL")
            results.append(MLPrediction(
                signal=signal,
                confidence=probs[max_key],
                probabilities=probs,
                timestamp=row.timestamp,
                close=row.close,
            ))

        return results

    def needs_retrain(self, max_age_hours: float = 168.0) -> bool:
        """Check if model needs retraining based on age."""
        if self.trained_at is None:
            return True
        age_hours = (time.time() - self.trained_at) / 3600.0
        return age_hours > max_age_hours

    def _build_labels(
        self,
        candles: List[Candle],
        features: List[FeatureRow],
        lookahead: int,
        min_move_pct: float,
    ) -> np.ndarray:
        """Build 3-class labels aligned with feature rows.

        REDESIGNED: Directional labeling based on close-at-lookahead.
        - 0 (LONG): close[t+lookahead] >= close[t] * (1 + min_move_pct/100)
        - 1 (SHORT): close[t+lookahead] <= close[t] * (1 - min_move_pct/100)
        - 2 (NEUTRAL): price change within +/- min_move_pct
        - -1: insufficient future data (filtered out)
        """
        ts_to_idx = {c.ts: i for i, c in enumerate(candles)}
        # AUDIT-FIX: assert no duplicate timestamps to prevent silent overwrites
        if len(ts_to_idx) != len(candles):
            dups = len(candles) - len(ts_to_idx)
            raise ValueError(f"Duplicate timestamps detected in candles: {dups} duplicates")
        closes = np.array([c.close for c in candles], dtype=float)

        labels = np.full(len(features), -1, dtype=int)

        for fi, frow in enumerate(features):
            candle_idx = ts_to_idx.get(frow.timestamp)
            if candle_idx is None:
                continue

            future_idx = candle_idx + lookahead
            if future_idx >= len(candles):
                continue

            future_close = closes[future_idx]
            pct_change = (future_close - frow.close) / frow.close * 100.0

            if pct_change >= min_move_pct:
                labels[fi] = 0  # LONG
            elif pct_change <= -min_move_pct:
                labels[fi] = 1  # SHORT
            else:
                labels[fi] = 2  # NEUTRAL

        return labels
