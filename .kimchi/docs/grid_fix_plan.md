# Grid Trading Bot — Fix Plan

## Goal
Fix semua issue CRITICAL, HIGH, MEDIUM, dan LOW yang teridentifikasi pada audit grid trading bot.

---

## Chunk A — State Management & Data Integrity (`runner.py`)
**Complexity:** `complex` (data type migration + file I/O safety)  
**Files:** `src/grid_trading/runner.py`

### Changes
1. **Convert monetary fields to `Decimal`** in `GridState`:
   - `eth_balance`, `usdc_balance`, `start_eth`, `start_usdc`, `total_profit_usdc`, `center_price`, `emergency_trigger_price`, `highest_price_seen`, `order_size_usd`, `gas`, `proceeds`, `equity`
   - Update `equity_usd()` to use Decimal arithmetic
   - Add `__post_init__` to ensure Decimal conversion from float inputs

2. **JSON serialization for Decimal**:
   - `_save_state`: pass `default=str` to `json.dumps()` for Decimal values
   - `_load_state`: parse monetary strings back to `Decimal`

3. **Atomic save**:
   - Write to `state_path.with_suffix('.json.tmp')`, then `os.replace()` to final name
   - Wrap in try/except; if save fails, log ERROR and do not overwrite existing state

4. **Load state validation**:
   - If file exists but parse fails, log WARNING with exception text, then return `None` (fresh start)
   - Validate `center_price > 0`, `grid_size_pct > 0` after load; reset to fresh if invalid

---

## Chunk B — Safety & Risk Circuit Breakers (`runner.py`)
**Complexity:** `complex` (bidirectional stop + real-time loop changes)  
**Files:** `src/grid_trading/runner.py`

### Changes
1. **Bidirectional emergency stop**:
   - Rename parameter to `emergency_stop_pct` to apply to **both** upside and downside
   - Compute `price_deviation_pct = abs(price - center_price) / center_price * 100`
   - If `price_deviation_pct > opts.emergency_stop_pct`, trigger stop regardless of direction
   - Update log/telegram messages to say "price moved X% from center" instead of "dropped"

2. **Defensive center_price guard**:
   - Before computing deviation, check `state.center_price > 0`; if not, log CRITICAL, deactivate grid, return

3. **Inventory cap recompute inside loop**:
   - Move `eth_pct_of_equity > opts.inventory_cap_pct` check to **inside** the `for level in state.levels:` loop
   - Recompute after each BUY fill; re-estimate `equity = state.equity_usd(price)` after each trade

4. **Price validation on candles**:
   - After `price = float(candles_5m[-1].close)`, assert `math.isfinite(price) and price > 0`
   - If invalid, log CRITICAL and skip tick (return without trading)

---

## Chunk C — Trading Logic Correctness (`runner.py`)
**Complexity:** `complex` (profit tracking redesign + dedup)  
**Files:** `src/grid_trading/runner.py`

### Changes
1. **Realized PnL with weighted average cost basis**:
   - Add `eth_cost_basis: Decimal = Decimal(0)` and `eth_total_cost: Decimal = Decimal(0)` to `GridState`
   - On BUY: update `eth_total_cost += order_size_usd`, track running average
   - On SELL: `profit = (price - cost_basis) * eth_to_sell`
   - Remove buggy `for bl in state.levels` profit search

2. **Mirror level dedup across all levels**:
   - In `_mirror_level()`, remove `and not lv.filled` from dedup check
   - Check `abs(lv.price - new_price) < step * 0.1` regardless of fill status

3. **Remove dead code `highest_price_seen`**:
   - Remove field from `GridState`, `_save_state`, `_load_state` if not used
   - Alternatively, implement a simple trailing pause if `price > highest_price_seen * 1.10` — but audit says it’s dead, safer to remove

4. **Move dynamic imports to top level**:
   - Import `get_grid_action`, `is_state_stale` from `src.top_detector.shared_state` at module level
   - Keep a boolean flag `_top_detector_available` set in module init; use that instead of try/except per tick
   - Same for bottom_detector

5. **Telegram notification safety**:
   - Ensure `tg` is not None before calling `tg.info()`

---

## Chunk D — CLI Input Validation (`grid_cli.py`)
**Complexity:** `simple`  
**Files:** `src/grid_cli.py`

### Changes
1. Add `argparse` type validators:
   - Positive float: `usdc > 0`, `eth >= 0`, `grid_pct > 0`, `inventory_cap in (0, 100)`, `emergency_stop_pct > 0`
   - Positive int: `grids > 0 and grids <= 50`
   - `poll_seconds > 0`

2. Add post-parse validation block after `args = parser.parse_args()`:
   - Print error and `sys.exit(1)` on invalid values

---

## Chunk E — Backtest Fidelity & Metrics (`backtest.py`)
**Complexity:** `simple`  
**Files:** `src/grid_trading/backtest.py`

### Changes
1. **Add gas cost to backtest**:
   - Add `gas_usd_per_swap: float = 0.30` to `GridConfig`
   - In buy simulation: `usdc_balance -= (order_usdc + gas_usd_per_swap)` (or deduct gas separately)
   - In sell simulation: `usdc_balance += usdc_received - gas_usd_per_swap`
   - Update `total_fees_paid` to include gas

2. **Honest Sharpe labeling**:
   - Add comment: `# NOTE: This pseudo-Sharpe uses equity mark-to-market changes, not realized returns`
   - Rename internal variable from `sharpe_ratio` to `pseudo_sharpe_ratio` or document clearly in `GridMetrics` docstring

---

## Chunk F — Platform & Resilience (`runner.py`)
**Complexity:** `simple`  
**Files:** `src/grid_trading/runner.py`

### Changes
1. **Windows signal handler fallback**:
   - Catch `NotImplementedError` from `add_signal_handler`
   - If raised, use `signal.signal(signal.SIGINT, lambda s, f: stop.set())` instead
   - Wrap in platform check: `if sys.platform == "win32":` use `signal.signal`

2. **Minimum poll interval guard**:
   - After parsing opts, clamp `poll_seconds = max(poll_seconds, 10.0)` (or 5.0)
   - Log INFO if clamped

3. **CSV log header safety**:
   - In `_log_trade()`, always write header if file is new OR if file size is 0
   - Use a small lock file or atomic append if multiple instances possible (simple: skip for now, just add file size check)

---

## Acceptance Criteria

1. `python -m pytest tests/` passes (or existing tests still pass)
2. `python -m mypy src/grid_trading/runner.py` type checks (if mypy available)
3. Manual run `python -m src.grid_cli status` with a test state file works
4. Backtest `python -m src.grid_trading.backtest` still runs successfully with sample data
5. All 14 audit issues addressed with inline comments referencing `# AUDIT-FIX: <issue #>`
