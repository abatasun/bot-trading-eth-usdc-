# ML Scalper Multi-Timeframe Refactor Plan

## Goal ML Scalper: Model 4H + Execution 15m

User wants:
- **Model/Analysis timeframe**: 4H (higher TF for trend stability)
- **Execution timeframe**: 15m (lower TF for responsive entry/exit)

## Architecture

```
Every 15m:
  1. Fetch 15m candles → for live price
  2. Fetch 4H candles  → for model features
  3. Compute features from 4H candles
  4. Model predicts using 4H features
  5. Execute decision (BUY/SELL/HOLD) using 15m price
  6. SL/TP checked every 15m (more responsive)
```

## Changes

### 1. `src/ml_scalper_cli.py`
- Rename `fetch_binance_1h()` → `fetch_binance()` 
- Add `interval: str = "1h"` parameter
- Update all callers

### 2. `ml_scalper_loop.py`
- `POLL_SECONDS = 900` (15m)
- Sleep to next 15m boundary
- Fetch 15m candles for price
- Fetch 4H candles for model features
- Pass 4H candles to `runner.tick()`

### 3. `src/ml_scalper/runner.py`
- `tick()` receives 4H candles as-is (feature engine agnostic to interval)
- Price from 15m close

### 4. `ml_scalper_run.bat`
- Update title/messages to reflect 15m execution

## Limitations
- Model (`logs/ml_scalper_model.pkl`) was trained on **1H** data
- If using 4H data for features, model must be **retrained** with 4H data
- Retrain: `python -m src.ml_scalper_cli train --days 365`
  (with 4H candles passed to feature engine)
- Without retrain: model might work suboptimally but won't crash

## Acceptance Criteria
1. Loop polls every 15m (900s)
2. Fetches both 15m (price) and 4H (model) candles
3. No syntax errors
4. Smoke test passes
5. Training command documented for 4H retrain
