# Grid Trading Bot — Logic Error Audit Report

**Date:** 2026-06-11
**Scope:** Grid trading submodule (`src/grid_trading/`)
**Goal:** Identify logic errors in grid execution, regime gating, and fund-safety risks

---

## 1. Executive Summary

The grid bot is **simpler** than the swing accumulator but carries a hidden fund-safety flaw: **there is no stop-loss, inventory cap, or circuit breaker for extreme price moves.** In a strong downtrend that the 4H regime detector lags to catch, the grid can fill multiple buy levels and accumulate a large ETH position with no exit mechanism.

| Category | Count | Severity |
|----------|-------|----------|
| Fund-safety | 2 | 1 CRITICAL, 1 HIGH |
| Logic/accuracy | 3 | 1 HIGH, 2 MEDIUM |
| Performance / UX | 2 | MEDIUM / LOW |

---

## 2. Fund-Safety Flaws

### 2.1 No Stop-Loss, No Inventory Cap, No Circuit Breaker (CRITICAL)

**File:** `src/grid_trading/runner.py` **Lines: ~125, ~360**

If ETH enters a strong downtrend:
1. The grid creates **buy levels below center**.
2. Price drops through multiple levels → bot buys more ETH at each level.
3. Bot PAUSES only after the **next** regime check (4H candle close, up to 4 hours later).
4. During that lag, price can drop 10–20% → multiple fills.
5. **There is no stop-loss, no max inventory cap, and no forced de-risk.**

The grid just keeps buying with `order_size_pct = 6%` per level. With 8 levels, that's ~48% of capital at risk. In a flash crash, all 8 levels could fill within one tick (5 minutes) if the drop is sharp.

**Compared to swing bot:** Swing has `emergency_dd_pct = 15%`. Grid has **none**.

**Fix recommendation:**
- Add `inventory_cap_pct` (e.g. 60%) — stop buying if ETH > 60% of equity
- Add `total_at_risk_pct` (e.g. 50%) — stop buying if total grid orders filled exceed 50% of equity
- Add `emergency_stop_price` — deactivate grid if price drops >X% from center within Y minutes
- Wire `emergency_stopped` flag into grid state and check it before every fill

---

### 2.2 Top Detector "Pause" Does NOT Block SELL (HIGH)

**File:** `src/grid_trading/runner.py` **Lines: ~350–360**

```python
if level.side == "buy" and price <= level.price:
    if _top_grid_action in ("pause", "shrink"):
        continue  # blocks BUY only
    ...
elif level.side == "sell" and price >= level.price:
    # NO top detector check here
    ... sell executes freely ...
```

When top detector says `pause` or `shrink`, the intent is to **reduce exposure** or **pause trading**. But the code only blocks BUY. SELLs are unblocked. This means the bot distributes ETH inventory as price rises back into sell levels, which might be desired (take profit). However, if the intent of `shrink` is to reduce position size, the bot should also block or reduce SELLs so it doesn't dump the entire grid inventory.

**Fix recommendation:**
- Clarify intended behavior of `shrink` in top detector docs
- If `shrink` = reduce exposure, block BOTH buy and sell (or allow sell only at internal levels, not outer levels)

---

## 3. Logic Errors

### 3.1 Grid Level Filled Once, Never Replenished (HIGH)

**File:** `src/grid_trading/runner.py` **Lines: ~340, ~390**

```python
for level in state.levels:
    if level.filled:
        continue  # SKIPPED FOREVER
    ... # trade logic
```

Once a grid level is filled, it is **permanently skipped**. This is not standard grid trading behavior. In a proper grid bot:
- If buy at Level 1 fills → place a NEW sell order at Level 1 + 1 grid step
- If sell at Level 1 fills → place a NEW buy order at Level 1 - 1 grid step

**Current behavior:** Each level fires exactly once. After all levels are filled, the grid becomes a passive HOLD with no exit.

**Fix recommendation:**
After a level fills, mirror the order to the opposite side:
```python
# After buy fills at level i, place sell at level i+1 (if not exists)
# After sell fills at level i, place buy at level i-1 (if not exists)
```

This doubles grid capital efficiency.

---

### 3.2 Rebalance Resets Filled History (MEDIUM)

**File:** `src/grid_trading/runner.py` **Lines: ~295–305**

```python
if dist_from_center > 5.0:
    state.center_price = price
    state.levels = _build_grid(price, opts.grid_size_pct, opts.num_grids)
    # filled state LOST — all levels become unfilled
```

When price moves >5% from center, the grid rebuilds and **loses the `filled` history** on all levels. This is intentional (new grid area) but means:
- If old levels were partially filled, those trades are "forgotten" from the grid's perspective.
- The bot might re-trade levels that it already traded before, without knowing.
- `state.total_profit_usdc` is cumulative, but per-level accounting is lost.

**Fix recommendation:**
- Track historical level data separately from active grid
- Or append rebalance event to log with full state snapshot

---

### 3.3 Sell Profit Uses First Filled Buy (FIFO), Not Matching Cost Basis (MEDIUM)

**File:** `src/grid_trading/runner.py` **Lines: ~370–380**

```python
for bl in state.levels:
    if bl.side == "buy" and bl.filled and bl.fill_price > 0:
        profit = (price - bl.fill_price) * eth_to_sell
        break  # grabs FIRST filled buy, not the matching one
```

If the bot bought ETH at $2,100 (level 1) and $1,950 (level 2), and then sells at $2,050, the profit calc uses the $2,100 buy — announcing a loss even though the sell is profitable against $1,950. This is misleading for reporting.

**Fix recommendation:**
- Use average buy price (`state.eth_balance / total_ETH_bought`) for profit calc
- Or track a proper FIFO/LIFO inventory queue

---

## 4. Other Issues

### 4.1 No Concurrent Write Lock on Grid Logs (MEDIUM)

**File:** `src/grid_trading/runner.py` **Lines: ~105–120** (`_log_trade`)

Same issue as swing bot: `_log_trade` opens file in append mode without file locking. If user runs `run_all_bots.bat` or `run_2bots.bat`, multiple processes can write to `grid_trades.csv` simultaneously.

**Fix:** Apply `filelock` (same fix as swing bot `runner.py`).

### 4.2 Rebalance Threshold Hardcoded at 5.0% (LOW)

**File:** `src/grid_trading/runner.py` **Line: ~293**

`dist_from_center > 5.0` is hardcoded. Should be a configurable parameter in `GridRunnerOptions`.

---

## 5. Fix Checklist

| Priority | Issue | File | Fix |
|----------|-------|------|-----|
| P0 | No stop-loss / inventory cap | `runner.py` | Add `inventory_cap_pct`, `emergency_stop_price`, `max_at_risk_pct` |
| P1 | Top detector doesn't block sell | `runner.py:350` | Block both sides on `shrink` |
| P1 | Grid levels never replenish | `runner.py:340` | After fill, mirror order to opposite side |
| P2 | Rebalance resets fill history | `runner.py:298` | Maintain fill archive separately |
| P2 | Profit calc uses wrong basis | `runner.py:375` | Use avg cost basis |
| P2 | No filelock on logs | `runner.py:105` | Add `filelock.FileLock` |
| P3 | Rebalance threshold hardcoded | `runner.py:293` | Add to `GridRunnerOptions` |

---

## 6. Comparison: Grid vs Swing

| Feature | Swing Accumulator | Grid Trading |
|---------|-------------------|--------------|
| Emergency stop | ✅ `emergency_dd_pct=15%` | ❌ None |
| Inventory cap | ✅ `max_trades_per_day=8` | ❌ None |
| Regime filter | ✅ Both buy/sell gated | ✅ Regime gated (4H) |
| Stop-loss | ✅ TP/SL via indicators | ❌ None |
| Top detector | ✅ Blocks buy | ⚠️ Blocks buy only |
| File lock | ✅ Fixed | ❌ Not fixed |

---

*Report generated from direct source audit of `src/grid_trading/runner.py` and `src/grid_trading/backtest.py*.*
