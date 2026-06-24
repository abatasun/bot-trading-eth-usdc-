## Verdict: NEEDS_REVISION

---

## Build Feasibility

- **Chunk 1: APPROVED** — The change is exactly as described. Both `approve_weth(amount: int)` and `approve_usdc(amount: int)` already receive the `amount` parameter (lines 151, 174 in `uniswap_v3.py`). The `cur >= amount` short-circuit at lines 159 and 182 is preserved. Call sites at lines 234 (`approve_weth(amount_wei)`) and 253 (`approve_usdc(amount)`) pass the exact amount and will work unchanged. Single-line edits at lines 163 and 182 — no design decisions needed.

- **Chunk 2: NEEDS_REVISION** — Multiple gaps prevent a standard-tier Builder from implementing without inventing design decisions:
  1. **`daily_pnl` field missing**: `SwingPolicyState` (policy.py:123-145) has no `daily_pnl` field. Plan says "add this field if not present, default 0.0" but doesn't specify *how it gets updated*. The `commit()` function (policy.py:552-566) updates tranche counters and timestamps but not PnL. Builder must invent PnL calculation logic (daily reset? realized vs unrealized?).
  2. **Config values missing from Settings**: `SWING_MAX_DAILY_LOSS_USD` and `SWING_MIN_USDC_RESERVE_PCT` do not exist in `config.py`. Builder must add them to `Settings` class with defaults.
  3. **SELL path allocation floor unclear**: Plan says "with `usd_to_spend = 0` or negative since it's a sale" but the allocation check is "post-trade USDC ≥ start_usdc × 0.10". For SELL, USDC *increases*, so this check would never block — but the intent (reserve floor) only makes sense for BUY. Plan doesn't clarify if SELL needs a different check (e.g., ETH reserve floor).
  4. **Trade frequency CSV parsing**: Counting rows in last 7 days from CSV requires date parsing (`ts_utc` column format ISO8601). Doable but non-trivial; plan treats it as trivial.
  5. **Helper signature parameters**: `_pre_trade_risk_check(state, snap, usd_to_spend, log_path, start_usdc, web3_stack, settings)` — all are available in `_exec_live` scope, but `state` is `StoredSwingState` (has `policy_state: SwingPolicyState`), `snap` is `AccountSnapshot`, `opts` has `log_path` and `start_usdc`. Wiring is feasible but the `daily_pnl` gap remains.

---

## Complexity Accuracy

- **Chunk 1: simple — CORRECT** — No concurrency, no new architecture, two single-line edits (`2**256 - 1` → `amount`), existing tests can be extended. Matches "simple" tier.

- **Chunk 2: simple — INCORRECT** — Should be **moderate**. Reasons:
  - Adds new field to `SwingPolicyState` (cross-file change: policy.py + runner.py)
  - Adds two new config fields to `Settings` (config.py)
  - Requires PnL tracking logic design (not specified)
  - CSV date parsing + 7-day window counting
  - Wiring into two execution paths with different semantics (BUY vs SELL)
  - New test file with 6 test cases including CSV temp file manipulation

---

## Chunk Scope

- **Chunk 1: COHESIVE** — Single concern (exact-amount approval), single file, no unrelated changes.

- **Chunk 2: COHESIVE BUT COULD BE SPLIT** — All four checks serve "pre-trade risk gate" but have different implementation concerns:
  - (a) Daily loss + allocation floor: need `daily_pnl` field, config, PnL logic
  - (b) Trade frequency + gas reserve: CSV parsing, existing `min_eth_for_gas` setting
  Could split into two chunks (state/config changes vs CSV/gas checks), but keeping as one is acceptable since they share the same helper function and wiring points. **Verdict: acceptable as single chunk.**

---

## Test Coverage

- **Chunk 1: SUFFICIENT** — Three tests cover exact amount, skip-when-approved, and USDC symmetry. Uses mocked `AsyncWeb3`/contract — no network needed. `pytest-asyncio` configured (`pytest.ini:2`).

- **Chunk 2: GAPS** — Proposed tests cover the four check branches but:
  - No test for `daily_pnl` update logic (since plan doesn't specify it)
  - No integration test verifying the helper is actually called before swap in `_exec_live`
  - Trade frequency test writes CSV but doesn't verify date parsing edge cases (timezone, malformed rows)
  - Missing: test that SELL path calls helper (plan says "symmetric" but SELL semantics differ)

---

## Out-of-Scope Review

| Deferred Item | Verdict | Reason |
|---|---|---|
| Swing RSI bottleneck (`.env` SWING_BUY_RSI_MAX=28 vs default 35) | **CORRECT_TO_DEFER** | Config tuning, not fund-safety. Zero trades is a usability issue, not a loss-of-funds risk. |
| Shallow buy bootstrap (`last_sell_ts is not None` blocks first run) | **CORRECT_TO_DEFER** | Strategy logic gap, not fund-safety. Doesn't cause unbounded losses. |
| Risk agent coordinator wiring (full MCP integration) | **CORRECT_TO_DEFER** | Architectural refactor (Phase 3). Local helper in runner is sufficient stopgap for P0. |
| Grid rebalance threshold hardcoded `5.0` literal | **CORRECT_TO_DEFER** | Grid strategy, unrelated to Swing runner. Separate codebase area. |

---

## Specific Gaps (NEEDS_REVISION)

1. **`daily_pnl` field and update logic undefined** (Chunk 2, `policy.py:123-145`, `policy.py:552-566`)
   - `SwingPolicyState` lacks `daily_pnl`. Plan says "add field if not present" but doesn't specify:
     - Is it *realized* daily PnL (sum of closed trade PnL) or *unrealized* (mark-to-market)?
     - When does it reset? Midnight UTC? How does it survive restarts (persist in state file)?
     - Where is it updated? `commit()` only has `decision` and `state` — no price delta info.
   - **Fix**: Plan must specify exact field definition, reset logic, and update location (likely in runner after `_exec_live` calculates `usdc_delta`/`eth_delta`).

2. **Missing config fields in Settings** (Chunk 2, `config.py`)
   - `SWING_MAX_DAILY_LOSS_USD` and `SWING_MIN_USDC_RESERVE_PCT` don't exist. Builder must add them.
   - **Fix**: Add to plan: "Add `swing_max_daily_loss_usd: float = 200.0` and `swing_min_usdc_reserve_pct: float = 0.10` to `Settings` class."

3. **SELL path risk check semantics undefined** (Chunk 2, `runner.py:~245-285`)
   - Allocation floor check ("post-trade USDC ≥ 10% start_usdc") only makes sense for BUY (USDC decreases). For SELL, USDC increases — check would never block.
   - Gas reserve check applies to both. Daily loss applies to both. Trade frequency applies to both.
   - **Fix**: Plan must specify what checks run for SELL (e.g., "for SELL: skip allocation floor; add ETH reserve floor check: post-trade ETH ≥ min_eth_reserve").

4. **Trade frequency CSV date parsing details missing** (Chunk 2, `runner.py` log format)
   - CSV `ts_utc` column is ISO8601 (e.g., `2026-06-24T14:30:00+00:00`). Plan says "count rows in last 7 days" but doesn't specify:
     - Timezone handling (assume UTC)
     - Header row skip
     - Malformed row tolerance
   - **Fix**: Add note: "Parse `ts_utc` as UTC, skip header, count rows where `ts >= now - 7 days`."

5. **Complexity tier correction** (Chunk 2)
   - Change "simple" → "moderate" in plan header and Build Order table.

---

## Summary

**Chunk 1 is ready to build.** **Chunk 2 needs the five gaps above resolved** before a standard-tier Builder can implement without inventing design decisions. The core architecture (local helper, wiring points, test structure) is sound — only the underspecified details block approval.
