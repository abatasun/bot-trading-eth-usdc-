# ML Scalper Bot Audit Report

**Date:** 2026-06-11  
**Scope:** `src/ml_scalper/runner.py`, `src/ml_scalper/model.py`, `src/ml_scalper/policy.py`, `src/ml_scalper/state_store.py`, `src/ml_scalper/config.py`, `src/ml_scalper/features.py`  
**Verdict:** **NEEDS_FIXES**

---

## CRITICAL Issues

### 1. `asyncio.run()` Called Inside Running Event Loop
**File:** `src/ml_scalper/runner.py`  
**Lines:** ~230–245 (inside `_tick()`)  
**Severity:** CRITICAL

```python
# Inside async def _tick(...):
deriv_ctx = asyncio.run(self._onchain_signals.fetch())
```

`asyncio.run()` **cannot be called from within a running event loop**. Since `_tick()` is itself an async function called from `run_loop()` inside an event loop, this line will raise:

```
RuntimeError: asyncio.run() cannot be called from a running event loop
```

This means the derivatives/onchain signals feature is **completely broken** in the main loop. The `try/except` catches it so the bot doesn't crash, but `deriv_ctx` is always `None`, so all derivatives filters (contrarian signal, leverage sentiment, taker buy ratio) are **silently disabled**.

**Fix:** Use `await self._onchain_signals.fetch()` instead. Ensure `OnchainSignals.fetch()` is an async method. Cache the task properly.

---

### 2. Synchronous `requests.post()` Blocks Async Event Loop
**File:** `src/ml_scalper/runner.py`  
**Lines:** ~415–430 (`_notify_tick`), ~460–475 (`_notify_trade`)  
**Severity:** CRITICAL

Both Telegram notification methods call:
```python
requests.post(url, json={...}, timeout=10)
```

Inside async `_tick()`. This is a **blocking HTTP call** in an async event loop. If the Telegram API is slow or unresponsive, the entire trading loop is blocked for up to 10 seconds — missing tick windows and potentially skipping time-sensitive trades.

**Fix:** Replace with `aiohttp` (already imported) or wrap in `asyncio.to_thread()` / use `aiohttp.ClientSession`.

---

### 3. `consecutive_losses` Counter Never Updated → Loss Brake Always Inactive
**File:** `src/ml_scalper/policy.py`  
**Lines:** `record_loss()`, `record_win()` exist but...  
**File:** `src/ml_scalper/runner.py`  
**Lines:** `commit()` (called from `execute_decision()`)  
**Severity:** CRITICAL

Policy has a loss brake feature:
```python
if state.consecutive_losses >= cfg.max_consecutive_losses:
    return MLScalpDecision(...reason="loss_brake...")
```

But `record_loss()` and `record_win()` are **never called anywhere in the codebase**. The `commit()` function updates `total_buys/sells` but does not analyze trade outcomes. Thus `consecutive_losses` is **always 0**, and the loss brake is **completely non-functional**.

**Impact:** The bot will keep trading through losing streaks without the safety brake designed to pause it.

**Fix:** Track realized PnL per trade. In `execute_decision()`, compute `realized_pnl` from trade outcome and call `state.record_loss()` / `state.record_win()` accordingly. This requires tracking entry cost basis.

---

## HIGH Issues

### 4. `last_buy_price` Cleared on ANY Sell → Breaks Partial Position SL/TP
**File:** `src/ml_scalper/policy.py`  
**Lines:** `commit()` — `state.last_buy_price = None` on SELL  
**Severity:** HIGH

After a SELL action, `commit()` unconditionally clears:
```python
state.last_buy_price = None
state.last_buy_bar_ts = None
```

If the sell was a **partial sell** (e.g., only 25% of ETH sold via `sell_tranche_pct`), the remaining position's entry price tracking is destroyed. The stop-loss and take-profit checks in `evaluate()` depend on `last_buy_price` to compute `pnl_pct`. After partial sells:
- SL/TP will not trigger on the remaining position
- `has_position` becomes `False`
- The remaining ETH has no protective exits

**Fix:** Only clear `last_buy_price` when `eth_balance` drops below minimum threshold, or track position cost basis separately from trade bookkeeping.

---

### 5. `min_hold_bars` Is Actually Hours, Not Bars
**File:** `src/ml_scalper/policy.py`  
**Lines:** ~380–385 (in SELL handler)  
**Severity:** HIGH

```python
bars_held = (now_ts - state.last_buy_bar_ts) / 3600.0  # hours (1h bars)
if bars_held < cfg.min_hold_bars:
```

The variable is named `bars_held` and the config field is `min_hold_bars`, but the division by 3600 converts to **hours**. With `min_hold_bars = 2`, this enforces a **2-hour minimum hold**, not 2 bars.

**This is a units mismatch.** If the user sets `min_hold_bars = 2` expecting 2 × 5-minute bars = 10 minutes, they instead get 2 HOURS.

**Fix:** Rename config field to `min_hold_hours` or divide by bar interval (300 seconds for 5m candles) instead of 3600.

---

### 6. Model Labels Can Have Timestamp Collisions
**File:** `src/ml_scalper/model.py`  
**Lines:** `_build_labels()`  
**Severity:** HIGH

```python
ts_to_idx = {c.ts: i for i, c in enumerate(candles)}
```

This builds a dict from timestamp → candle index. If two candles have the same timestamp (e.g., from data gaps, duplicates, or exchange downtime), the dict silently overwrites the earlier index. The label for that timestamp will point to the wrong candle, potentially creating:
- Future data leakage (label using closer future candle)
- Incorrect classification

**Fix:** Assert no duplicate timestamps before building the dict, or use `enumerate` directly without the dict mapping.

---

## MEDIUM Issues

### 7. Cost Gate Formula Uses Arbitrary Magic Number
**File:** `src/ml_scalper/policy.py`  
**Lines:** ~340–345  
**Severity:** MEDIUM

```python
edge_pct = (prob - 0.50) * cfg.estimated_cost_pct * 10.0  # scale to PnL space
```

The `* 10.0` multiplier has **no mathematical basis**. If `prob = 0.60` and cost = 0.1%:
- `edge_pct = 0.10 * 0.10 * 10 = 0.10%`
- `min_edge = 0.10 * 1.2 = 0.12%`
- Result: no trade despite 60% confidence

This formula makes the cost gate extremely conservative with no justification. If the expected move size is 0.5%, the edge from 60% confidence should be compared against that, not an arbitrary scaled cost.

**Fix:** Replace with actual expected PnL: `(prob * expected_move_pct) - cost_pct`.

---

### 8. `execute_decision` Commits State Before Trade Execution
**File:** `src/ml_scalper/runner.py`  
**Lines:** `execute_decision()`  
**Severity:** MEDIUM

```python
commit(decision, self.state)  # updates state timestamps, counters
save_state(self.state, ...)    # persists
```

`commit()` is called **before** checking if the trade executed successfully. In paper mode this is safe (no external failure), but for future live mode integration, this is incorrect. State should only be committed AFTER successful execution.

**Fix:** Reorder: execute first, then `commit()`, then `save_state()`.

---

### 9. No Realized PnL Tracking in Paper Mode
**File:** `src/ml_scalper/runner.py`  
**Severity:** MEDIUM

`execute_decision()` updates balances but does not track realized PnL per trade. The `MLScalpPolicyState` has no `total_pnl_usd` or `total_fees_usd`. The only PnL metric is the mark-to-market `equity_usd`, which conflates unrealized gains with realized trading performance.

**Fix:** Add `total_realized_pnl` and `total_fees` to state, and compute realized PnL on each SELL using cost basis.

---

### 10. Walk-Forward Folds Can Be Empty with Small Datasets
**File:** `src/ml_scalper/model.py`  
**Lines:** `train()` — fold size calculation  
**Severity:** MEDIUM

```python
fold_size = len(X) // (n_folds + 2)
```

With the minimum `len(X) = 2000` and `n_folds = 5`:
- `fold_size ≈ 285`
- `held_out_start = 1710`
- Held-out eval set = 290 rows (acceptable)

But if `n_folds = 10` (user-configurable), `fold_size = 166`, and with some folds the `test_end <= test_start` check will trigger early, leaving fewer models in the ensemble.

**Fix:** Add validation that `len(X) >= (n_folds + 2) * 100` or similar minimum.

---

### 11. `_notify_tick` Sends Telegram on Every Near-Threshold Tick
**File:** `src/ml_scalper/runner.py`  
**Lines:** `_notify_tick()`  
**Severity:** MEDIUM

```python
is_near_threshold = conf >= 0.55
has_real_action = action in ("BUY", "SELL")
if is_neutral_hold and not is_near_threshold:
    return
```

With `confidence_threshold = 0.58`, any tick with confidence ≥ 0.55 (even HOLD/NEUTRAL) triggers a Telegram message. In volatile markets, this can spam notifications every 5 minutes.

**Fix:** Add rate limiting or raise the notification threshold.

---

## LOW / INFO Issues

### 12. Duplicate Timestamp Handling in State Store
**File:** `src/ml_scalper/state_store.py`  
**Severity:** LOW

`save_state()` uses atomic write with temp file — good. But `load_state()` does not validate that `updated_at` is monotonically increasing. If the clock jumps backward, `gap_seconds` becomes negative.

### 13. ` estimated_cost_pct` Used Inconsistently
**File:** `src/ml_scalper/runner.py`  
**Lines:** `execute_decision()`  
**Severity:** LOW

```python
cost_mult = 1.0 - self.settings.estimated_cost_pct / 100.0
```

If `estimated_cost_pct = 0.10` (default), `cost_mult = 0.999`. This means a 0.1% cost is applied. But in the policy cost gate, `estimated_cost_pct` is used as-is without `/ 100`. The cost gate compares `edge_pct` against `min_edge = estimated_cost_pct * min_edge_vs_cost_mult`. With defaults: `0.10 * 1.2 = 0.12` — but is 0.12 in percent or absolute? The inconsistency makes tuning confusing.

### 14. `deriv_ctx` Fetch Failure Silently Falls Back
**File:** `src/ml_scalper/runner.py`  
**Lines:** ~225–245  
**Severity:** INFO

If derivative data fetch fails, the code logs at `logger.debug` level and continues without the filter. This is acceptable but means the bot silently operates with reduced intelligence when Binance Futures API is unavailable.

---

## Summary

| Severity | Count | Key Issues |
|----------|-------|-----------|
| **CRITICAL** | 3 | `asyncio.run()` in running loop, blocking `requests.post()`, loss brake never activates |
| **HIGH** | 3 | Partial sell clears entry price, `min_hold_bars` is hours not bars, timestamp collision in labels |
| **MEDIUM** | 5 | Magic cost formula, commit-before-execute, no realized PnL, empty folds, notification spam |
| **LOW/INFO** | 3 | Clock gap, cost % inconsistency, silent fallback |

**Bottom line:** The ML Scalper has a functional ML pipeline but several runtime bugs that silently degrade safety features. The `asyncio.run()` and blocking HTTP calls should be fixed before any live deployment.
