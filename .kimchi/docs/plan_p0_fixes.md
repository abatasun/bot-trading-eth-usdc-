# Plan — P0 Fund-Safety Fixes

**Author:** orchestrator
**Date:** 2026-06-24
**Status:** Draft for Builder
**Scope:** Two CRITICAL/HIGH issues from `REPORT.md` that remain unfixed

---

## Background

The 2026-06-11 audit reports (`REPORT.md` for Swing, `GRID_REPORT.md` for Grid) flagged several CRITICAL/HIGH fund-safety issues. Re-verification on 2026-06-24 confirms:

| Issue | Severity | Status before this plan |
|---|---|---|
| Risk agent permits trades when portfolio=0 | 🔴 P0 | ✅ Fixed (verified at `risk_agent.py:426-432`) |
| Risk agent permits trades when midnight=0 | 🔴 P0 | ✅ Fixed (verified at `risk_agent.py:455-461`) |
| Grid: no stop-loss / inventory cap | 🔴 P0 | ✅ Fixed (verified at `grid_trading/runner.py:104-106`) |
| **Unlimited token approval (2²⁵⁶-1)** | 🔴 P0 | ❌ **STILL OPEN** |
| **Swing runner bypasses MCP risk infra** | 🟠 P1 | ❌ **STILL OPEN** |
| Top detector pause blocks BUY only | 🟠 P1 | ✅ Fixed (verified at `grid_trading/runner.py:469-477`) |

This plan addresses the **two remaining unfixed items**.

---

## Approach Overview

### Fix 1 — Exact-amount token approval (`uniswap_v3.py`)

**Risk if not fixed:** if the Uniswap router is ever compromised, the attacker can drain the full WETH and USDC balance of the bot wallet because approval is unlimited.

**Fix:** the `approve_weth` and `approve_usdc` methods already receive an `amount` parameter from the caller. Currently they pass `2**256 - 1` to the contract. Change them to pass `amount` directly. The existing `cur >= amount` short-circuit already provides idempotency.

### Fix 2 — Swing runner risk pre-checks (`accumulator_swing/runner.py`)

**Risk if not fixed:** Swing live-mode BUY path calls `executor.swap_usdc_to_eth(...)` directly, bypassing `RiskManagerAgent.check_daily_loss_limit()`, `check_allocation_limit()`, and `check_trade_frequency()`. A bug or extreme market event could cause unbounded losses.

**Fix:** add a lightweight `_check_swing_risk()` helper at the top of the BUY branch (and symmetrically for SELL). The helper checks:
1. Daily loss limit — using `SwingPolicyState.daily_pnl` (add this field if missing)
2. Allocation cap — ensure post-trade USDC ≥ reserve floor (e.g. 10% of starting USDC)
3. Trade frequency — count trades in the last 7 days from the CSV log, halt if > 3× baseline
4. ETH gas reserve — fail if ETH balance < gas reserve threshold

If any check fails, log a warning and skip the trade (return `False`).

**Design choice:** keep the helper local to the runner rather than instantiating a global `RiskManagerAgent`. Rationale: the Swing runner is a standalone entry point that doesn't share state with the MCP-coordinated main loop; instantiating a second `RiskManagerAgent` would split risk state. The local helper is sufficient for the Swing runner's needs and matches the existing architecture (runner already has its own state and options).

---

## Chunk 1 — Exact-amount token approval

**File:** `src/execution/uniswap_v3.py`
**Complexity:** simple
**Lines to change:** ~163, ~182
**Builder tier:** standard

### Change 1a — `approve_weth` (around line 163)

Before:
```python
tx = await weth.functions.approve(router, 2**256 - 1).build_transaction(
    {"from": self.account.address}
)
```

After:
```python
# Approve exactly the amount needed; the existing `cur >= amount` check above
# means we never re-approve when allowance is already sufficient.
tx = await weth.functions.approve(router, amount).build_transaction(
    {"from": self.account.address}
)
```

### Change 1b — `approve_usdc` (around line 182)

Before:
```python
tx = await usdc.functions.approve(router, 2**256 - 1).build_transaction(
    {"from": self.account.address}
)
```

After:
```python
# Approve exactly the amount needed.
tx = await usdc.functions.approve(router, amount).build_transaction(
    {"from": self.account.address}
)
```

### Tests — `tests/execution/test_uniswap_v3_approval.py` (new file)

Test the approve methods with a mocked `AsyncWeb3` and contract:

1. `test_approve_weth_uses_exact_amount` — when allowance is 0, build_transaction is called with `amount` (the input param), not `2**256 - 1`.
2. `test_approve_weth_skips_when_already_approved` — when `allowance >= amount`, no tx is sent (existing behavior preserved).
3. `test_approve_usdc_uses_exact_amount` — symmetric for USDC.

Use a fake/mock contract; do not require network or real keys. Use `pytest-asyncio` (project already uses pytest, see `pytest.ini`).

### Acceptance criteria
- [ ] Both `approve_weth` and `approve_usdc` use `amount` parameter instead of `2**256 - 1`
- [ ] New test file passes: `pytest tests/execution/test_uniswap_v3_approval.py -v`
- [ ] `grep -n "2 \*\* 256 - 1" src/execution/uniswap_v3.py` returns no results
- [ ] Existing tests still pass: `pytest tests/ -v`

---

## Chunk 2 — Swing runner risk pre-checks

**Files:**
- `src/accumulator_swing/runner.py` (helper + wiring)
- `src/accumulator_swing/policy.py` (add `daily_pnl` field to `SwingPolicyState`)
- `src/config.py` (add two new Settings fields)

**Complexity:** moderate (cross-file changes, PnL tracking logic, CSV date parsing)
**Lines to change:**
- `runner.py`: ~265-290 (BUY path), ~225-260 (SELL path), new helper above `_tick`
- `policy.py`: ~123-145 (`SwingPolicyState` dataclass), ~552-566 (`commit()` not changed — PnL updated in runner)
- `config.py`: `Settings` dataclass

**Builder tier:** standard

### Change 2a — Add `daily_pnl` field to `SwingPolicyState` (policy.py)

Add two fields to the `SwingPolicyState` dataclass (around line 123-145):

```python
# Daily PnL tracking (realized, reset at 00:00 UTC)
daily_pnl_usdc: float = 0.0
last_pnl_reset_date: str = ""  # ISO date "YYYY-MM-DD" of last reset
```

**Semantics:**
- `daily_pnl_usdc` is **realized** PnL (closed-trade PnL only, not mark-to-market)
- It is **additive**: each completed BUY/SELL adds `usdc_delta + eth_delta * price` to the running total (this is net USDC value change; fee is already netted in `usdc_delta`)
- It is reset to `0.0` when the UTC date changes
- Both fields are persisted via existing `state_store.save_state()` mechanism (no schema migration needed — just two new dataclass fields with defaults)

### Change 2b — Add config fields to `Settings` (config.py)

Add two new fields to the `Settings` dataclass:

```python
# Swing runner risk gates
swing_max_daily_loss_usd: float = float(os.getenv("SWING_MAX_DAILY_LOSS_USD", "200.0"))
swing_min_usdc_reserve_pct: float = float(os.getenv("SWING_MIN_USDC_RESERVE_PCT", "0.10"))
```

Defaults: $200 max daily loss, 10% USDC reserve floor.

### Change 2c — Add PnL update logic in runner.py after live trade

In `_exec_live` (around line 240-290, after `usdc_delta` and `eth_delta` are calculated post-swap), before the `_log_action()` call, add:

```python
# AUDIT-FIX: update realized daily PnL
_today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
if state.policy_state.last_pnl_reset_date != _today_utc:
    state.policy_state.daily_pnl_usdc = 0.0
    state.policy_state.last_pnl_reset_date = _today_utc
# Net USDC value change (usdc_delta is signed; eth_delta at current price)
state.policy_state.daily_pnl_usdc += usdc_delta + eth_delta * price
```

This runs for both BUY and SELL outcomes. Note: `price` here is the trade execution price.

### Change 2d — Add `_pre_trade_risk_check()` helper function

Add a new module-level helper function in `runner.py`:

```python
def _pre_trade_risk_check(
    *,
    state: StoredSwingState,
    snap: AccountSnapshot,  # from src.execution.web3_client
    is_buy: bool,
    usd_to_spend: float,  # 0 for SELL
    eth_to_sell: float,   # 0 for BUY
    price: float,
    log_path: Path,
    settings: Settings,
) -> tuple[bool, str]:
    """Returns (ok, reason). ok=False means skip the trade.
    
    Checks run for BOTH BUY and SELL:
      1. Daily loss limit (state.policy_state.daily_pnl_usdc <= -settings.swing_max_daily_loss_usd)
      2. Trade frequency (count rows in log_path with ts_utc in last 7 days; skip if > 30)
      3. Gas reserve (snap.eth_balance >= settings.min_eth_for_gas)
    
    Check runs ONLY for BUY:
      4. USDC allocation floor: post-trade USDC = (snap.usdc_balance - usd_to_spend) must be
         >= settings.swing_min_usdc_reserve_pct * state.start_usdc
    
    Check runs ONLY for SELL:
      5. ETH reserve floor: post-trade ETH = (snap.eth_balance - eth_to_sell) must be
         >= settings.min_eth_reserve (default 0.01 ETH)
    """
    # ... implementation
```

### Change 2e — Wire into BUY and SELL paths

**BUY path** (around line 265-290 of `runner.py`):
Before `try: tx_hash = await executor.swap_usdc_to_eth(...)`:

```python
risk_ok, risk_reason = _pre_trade_risk_check(
    state=state, snap=snap, is_buy=True,
    usd_to_spend=usd_to_spend, eth_to_sell=0.0,
    price=price, log_path=opts.log_path, settings=settings,
)
if not risk_ok:
    logger.warning("Skip LIVE BUY: risk check failed: %s", risk_reason)
    if tg and session:
        await tg.warn(session, f"BUY blocked by risk check: {risk_reason}")
    return False
```

**SELL path** (around line 225-260 of `runner.py`):
Before `try: tx_hash = await executor.swap_eth_to_usdc(...)`:

```python
risk_ok, risk_reason = _pre_trade_risk_check(
    state=state, snap=snap, is_buy=False,
    usd_to_spend=0.0, eth_to_sell=eth_to_sell,
    price=price, log_path=opts.log_path, settings=settings,
)
if not risk_ok:
    logger.warning("Skip LIVE SELL: risk check failed: %s", risk_reason)
    if tg and session:
        await tg.warn(session, f"SELL blocked by risk check: {risk_reason}")
    return False
```

### CSV date parsing — exact specification

Trade frequency check parses `log_path` (a CSV file). The implementation must:

1. Open the file with `csv.DictReader` (handles header skip)
2. For each row, parse the `ts_utc` column as UTC ISO8601: `datetime.fromisoformat(row["ts_utc"])`. If the parsed value is naive (no tzinfo), assume UTC.
3. On `ValueError` (malformed row), log a debug message and skip the row (do NOT crash)
4. Compute `cutoff = datetime.now(timezone.utc) - timedelta(days=7)`
5. Count rows where `ts >= cutoff` and `action in {"BUY", "SELL"}` (skip "HOLD" rows)
6. Return `(count > 30, reason_or_ok)`

Use stdlib only — no external deps. The `csv` and `datetime` modules are already imported in `runner.py`.

### Existing field references

- `state` parameter is `StoredSwingState` (has `.policy_state: SwingPolicyState`, `.start_usdc: float`)
- `snap` parameter is `AccountSnapshot` (has `.usdc_balance`, `.eth_balance`)
- `settings` is `Settings` (has `.min_eth_for_gas`, `.min_eth_reserve`, plus new fields from Change 2b)
- `AccountSnapshot` is imported from `src.execution.web3_client`

### Tests — `tests/accumulator_swing/test_risk_check.py` (new file)

1. `test_daily_loss_blocks_trade` — set `state.policy_state.daily_pnl_usdc = -300`, `swing_max_daily_loss_usd = 200` → expect `(False, contains "daily loss")`.
2. `test_daily_loss_allows_normal_trade` — set `daily_pnl_usdc = -50` → expect `(True, ...)`.
3. `test_usdc_allocation_floor_blocks_buy` — `start_usdc=6000`, `snap.usdc=700`, `swing_min_usdc_reserve_pct=0.10`, `usd_to_spend=500` → post-trade USDC=200 < 600 floor → block.
4. `test_usdc_allocation_floor_allows_buy` — same setup but `usd_to_spend=100` → post=600 ≥ 600 → pass.
5. `test_usdc_floor_skipped_on_sell` — `is_buy=False` → allocation floor check is skipped.
6. `test_eth_reserve_floor_blocks_sell` — `is_buy=False`, `eth_to_sell=2.0`, `snap.eth_balance=2.005`, `min_eth_reserve=0.01` → post-trade ETH=0.005 < 0.01 → block.
7. `test_eth_reserve_floor_skipped_on_buy` — `is_buy=True` → ETH reserve check is skipped.
8. `test_trade_frequency_blocks_overflow` — write 31 rows to a temp CSV log dated within last 7 days → block.
9. `test_trade_frequency_allows_normal` — write 5 rows → pass.
10. `test_trade_frequency_skips_hold_rows` — write 30 "BUY" + 5 "HOLD" rows → only count BUY/SELL → pass.
11. `test_trade_frequency_handles_malformed_row` — write 29 valid + 1 malformed row → count=29 → pass.
12. `test_gas_reserve_blocks_trade` — `snap.eth_balance < settings.min_eth_for_gas` → block.
13. `test_pnl_reset_on_new_utc_day` — `last_pnl_reset_date="2026-06-23"`, today=`2026-06-24` → `daily_pnl_usdc` reset to 0.

Use a `tmp_path` fixture for the CSV log; do not touch the real `logs/` directory.

### Acceptance criteria
- [ ] `daily_pnl_usdc` and `last_pnl_reset_date` fields exist on `SwingPolicyState` with defaults `0.0` and `""`
- [ ] `Settings.swing_max_daily_loss_usd` and `Settings.swing_min_usdc_reserve_pct` exist with defaults `200.0` and `0.10`
- [ ] `_pre_trade_risk_check()` function exists with keyword-only signature: `(state, snap, is_buy, usd_to_spend, eth_to_sell, price, log_path, settings) -> tuple[bool, str]`
- [ ] BUY path in `_exec_live` calls the helper before `executor.swap_usdc_to_eth(...)`; on fail, logs warning and returns False
- [ ] SELL path in `_exec_live` calls the helper before `executor.swap_eth_to_usdc(...)`; on fail, logs warning and returns False
- [ ] After successful BUY or SELL, `state.policy_state.daily_pnl_usdc` is updated with `usdc_delta + eth_delta * price`, with reset on UTC date change
- [ ] USDC allocation floor check runs ONLY for BUY; ETH reserve floor runs ONLY for SELL
- [ ] New test file passes: `pytest tests/accumulator_swing/test_risk_check.py -v` (all 13 cases)
- [ ] All existing tests still pass: `pytest tests/ -v`

---

## Out of Scope (Deferred)

These were identified during investigation but are NOT in this plan:

1. **Swing RSI bottleneck** — `.env` has `SWING_BUY_RSI_MAX=28`, but policy.py default is 35. This is the #1 reason Swing has 0 trades. Recommended follow-up: bump `.env` to 35. Trivial change, but flagged here for explicit user approval before applying (it widens the BUY gate).
2. **Shallow buy bootstrap** — shallow buy requires `last_sell_ts is not None`, so it never fires on first run. Recommended follow-up: relax to allow when `state.total_trades == 0`.
3. **Risk agent coordinator wiring** — fully wire `accumulator_swing/runner.py` through `AgentCoordinator` (not just local checks). Larger refactor; deferred to Phase 3.
4. **Grid rebalance threshold hardcoded** — `runner.py:286-300` still uses `5.0` literal instead of configurable option.

---

## Build Order

| Order | Chunk | Complexity | Depends on | Parallel? | Builder budget |
|---|---|---|---|---|---|
| 1 | Chunk 1 (approval fix + tests) | simple | nothing | yes (with Chunk 2) | 50k / 12 turns |
| 2 | Chunk 2 (swing risk pre-check + tests) | moderate | nothing | yes (with Chunk 1) | 80k / 18 turns |

Both chunks touch disjoint files (`uniswap_v3.py` vs `policy.py` + `config.py` + `runner.py`) and disjoint test files. Builder agents can run them concurrently via `run_in_background: true`.

**Budget note:** Chunk 2 is moderate because it adds new fields to `SwingPolicyState` and `Settings`, designs PnL tracking logic, parses CSV dates with edge cases, and writes 13 tests. A standard-tier Builder with the multi-file-package budget (80k tokens, 18 turns) should handle this without abort.

## Review

After both chunks complete, a Reviewer agent verifies:
1. No `2**256 - 1` remains anywhere in `src/execution/uniswap_v3.py`
2. `approve_weth` and `approve_usdc` use the `amount` parameter (not unlimited)
3. `SwingPolicyState` has the two new fields with correct defaults
4. `Settings` has the two new config fields with correct defaults
5. `_pre_trade_risk_check` exists with the documented keyword-only signature
6. `_pre_trade_risk_check` is called before every executor swap in `_exec_live` (both BUY and SELL)
7. PnL update logic in `_exec_live` resets `daily_pnl_usdc` on UTC date change
8. USDC floor check is BUY-only; ETH reserve check is SELL-only (verified by test cases)
9. All new + existing tests pass with `pytest tests/ -v` — no skipped tests
10. No security regressions: amount=0 edge case, malformed CSV, missing config all handled gracefully
