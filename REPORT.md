# Swing Accumulation Bot — Logic Error Audit Report

**Date:** 2026-06-11
**Scope:** Swing accumulator submodule (`src/accumulator_swing/`) + risk/coordinator integration
**Goal:** Identify logic errors causing excessive HOLD states and fund-safety risks

---

## 1. Executive Summary

The swing accumulation bot is **over-filtered** by design: a BUY signal requires **9+ strict conditions** to all be true simultaneously. This is the primary cause of the excessive HOLD states you reported. In addition, several **fund-safety flaws** exist in risk fallback logic, execution wiring, and migration routing.

| Category | Count | Severity Breakdown |
|----------|-------|-------------------|
| Fund-safety | 4 | 2 CRITICAL, 2 HIGH |
| Accuracy (over-filtering) | 3 | 2 HIGH, 1 MEDIUM |
| Performance / stale-state | 3 | 2 MEDIUM, 1 LOW |

---

## 2. Why the Bot Stays in HOLD (Accuracy Issues)

### 2.1 BUY Signal Requires 9+ Strict AND Conditions

**File:** `src/accumulator_swing/policy.py` **Lines: ~810 – ~890**

All of the following must be `True` for a standard BUY (re-accumulation):

| # | Condition | Default Threshold | Likelihood of Failure |
|---|-----------|-------------------|----------------------|
| 1 | USDC balance > min | > 50 USDC | Usually OK |
| 2 | Cooldown elapsed | ≥ 12 hours | Usually OK |
| 3 | Tranche not maxed | < 3 used | Usually OK |
| 4 | RSI oversold | ≤ **30.0** | Only in deep panic |
| 5 | Price below mean | ≤ **-3.0%** below EMA50 | Needs clear pullback |
| 6 | ATR panic spike | **1.5× – 3.5×** | Too narrow; misses genuine panic |
| 7 | Volume recovery | ≥ **1.2×** MA20 | Fails in quiet capitulation |
| 8 | Rejection candle | Required (`True`) | Uncommon pattern |
| 9 | Not parabolic | < **+8%** above EMA50 | Usually OK |
| 10 | EMA gate | EMA50(1H) > EMA200(1H) | Blocks early bear-market bottoms |
| 11 | Top detector | Not `no_new_longs/take_profit/close_all` | Depends on external state |
| 12 | On-chain whale | Sentiment ≥ -0.3 | Depends on external data |
| 13 | On-chain bullish score | ≥ -0.5 | Depends on external data |
| 14 | Bearish regime | Either not bearish OR bearish_block_buy=False | Blocks or shrinks in downtrend |

**Impact:** Any single failing condition blocks the trade and returns `HOLD`.

**Fix recommendation:**
1. **Lower RSI threshold** from 30 → 35 (already used with bottom boost). Line: `policy.py:124` (`buy_rsi_max`).
2. **Widen ATR spike band** from [1.5, 3.5] → [1.0, 4.5]. Line: `policy.py:129-130`.
3. **Lower volume recovery** from 1.2× → 0.9×. Line: `policy.py:131`.
4. **Disable rejection candle requirement** by default. Line: `policy.py:132` (`buy_require_rejection: bool = False`).
5. **Disable EMA gate** by default (`buy_disable_ema_gate = True`). Walk-forward already shows this filter is too conservative. Line: `policy.py:155`.

---

### 2.2 Shallow Buy Is Gated Heavily

**File:** `src/accumulator_swing/policy.py` **Lines: ~910 – ~980**

Shallow re-entry (designed to avoid being stuck in USDC during uptrends) requires:
- Prior SELL must have occurred (`state.last_sell_ts is not None`)
- USDC ratio ≥ **30%** of equity
- Bearish 4H **blocks entirely**
- RSI ≤ **42** (better than 30, but still restrictive)
- Volume ≥ **0.8×** (reasonable)

**Problem:** If the bot has never sold (first run), or if equity collapsed so USDC ratio < 30%, shallow buy never fires.

**Fix recommendation:**
- Lower `shallow_min_usdc_pct` from 0.30 → 0.15. Line: `policy.py:145`.
- Allow shallow buy even when `last_sell_ts is None` (first-run bootstrap). Line: `policy.py:~915`.

---

### 2.3 max_trades_per_day = 4 Is Restrictive

**File:** `src/config.py` / `src/accumulator_swing/policy.py` **Line: ~133**

With 3 tranches per cycle and daily limit of 4, the bot can do at most one full BUY cycle + one shallow buy per day. In volatile markets that hit multiple bottoms, the bot sits idle.

**Fix recommendation:**
- Raise `max_trades_per_day` from 4 → 8. Line: `policy.py:133`.

---

## 3. Fund-Safety Flaws

### 3.1 Risk Agent Permits Trades When Portfolio Value Is Missing (CRITICAL)

**File:** `src/mcp_agent/risk_agent.py` **Lines: ~300, ~319**

```python
if self._total_portfolio_value <= 0:
    return True  # Allows trade despite no portfolio data

if self._portfolio_value_at_midnight <= 0:
    return True  # Allows trade despite no baseline
```

**Impact:** If portfolio tracking fails (RPC error, price feed down), the risk agent **defaults to permitting trades** instead of blocking them. Unlimited loss exposure.

**Fix:** Change both to `return False` (block trade when data is missing).

---

### 3.2 Swing Runner Bypasses ALL MCP Risk Infrastructure (CRITICAL)

**Files:** `src/main.py` **Line: ~65**, `src/accumulator_swing/runner.py` **Lines: ~250–320**

- `main.py` runs `PullbackTrendStrategy` in the legacy loop. It **never calls** `accumulator_swing/runner.py`.
- `runner.py` executes trades directly via `executor.swap_usdc_to_eth()` **without** routing through `AgentCoordinator` or `RiskManagerAgent`.

**Impact:** The swing accumulator operates in a **risk-management vacuum**. None of the coordinator priority rules, daily loss limits, or allocation checks apply to swing trades.

**Fix:** Wire swing runner into the MCP coordinator pipeline, or at minimum replicate the `RiskManagerAgent` checks inside `runner.py` before executing.

---

### 3.3 On-Chain Safety Falls Back to Unsafe (HIGH)

**File:** `src/accumulator_swing/runner.py` **Lines: ~270–285**

If the on-chain context fetch fails (RPC timeout), the runner disables on-chain safety checks and proceeds with the trade.

**Fix:** Default to `HOLD` when on-chain data is unavailable, not `proceed without checks`.

---

### 3.4 Unlimited Token Approval (HIGH)

**File:** `src/execution/uniswap_v3.py` **Lines: ~159, ~169**

```solidity
approval_amount = 2**256 - 1  # Unlimited
```

**Impact:** If the Uniswap router is ever compromised, attacker can drain full token balance.

**Fix:** Approve only the exact amount needed for the swap (spender limit approval).

---

## 4. Execution / State Wiring Issues

### 4.1 Mode Switch Corrupts Paper Portfolio (MEDIUM)

**File:** `src/accumulator_swing/runner.py` **Line: ~213**

In live mode, `runner.py` updates `state.paper_portfolio` **only inside a conditional branch** that may not execute. Switching back to paper mode loads stale/zero balances.

**Fix:** Always update `state.paper_portfolio` atomically with `state.commit()`, regardless of trading mode.

---

### 4.2 Crash Between commit() and save_state() Loses Trades (MEDIUM)

**File:** `src/accumulator_swing/runner.py` **Line: ~444**

```python
policy.commit(decision, state)
# ...
state_store.save_state(state)  # Could crash before this
```

If the process crashes between `commit()` and `save_state()`, the tranche counter increments but is lost on restart → risk of re-trading the same tranche.

**Fix:** Use atomic write (write to temp file + rename) for state persistence. `state_store.py` already does this, but confirm it is called immediately after `commit()`.

---

### 4.3 Emergency Drawdown Too Loose (LOW)

**File:** `src/accumulator_swing/policy.py` **Line: ~85**

`emergency_dd_pct = 25.0` triggers only after a 25% equity drawdown. For a scalping/accumulation bot, 10–15% is more appropriate.

**Fix:** Lower to `15.0` in config or override via environment.

---

## 5. Routing / Migration Issue (HIGH)

### 5.1 Swing Accumulator Is NOT Wired Into Legacy Main Loop

**File:** `src/main.py` **Lines: ~65**

```python
strat = PullbackTrendStrategy(settings)
```

The legacy entry point only runs the pullback strategy. The swing accumulator must be launched separately (`python -m src.accumulator_swing.runner` or via MCP agent mode). After a recent code/config change, it is possible the swing runner is no longer being started.

**Fix:** Add swing runner to `main.py` trading loop or confirm it is launched via the MCP server in `mcp_agent/main.py`.

---

## 6. Prioritized Fix Checklist

| Priority | Issue | File | Fix |
|----------|-------|------|-----|
| P0 | Risk agent permits trades when portfolio=0 | `risk_agent.py:~300` | `return False` |
| P0 | Swing runner bypasses MCP risk infra | `runner.py, main.py` | Wire into coordinator or add local risk checks |
| P1 | BUY over-filtered (9+ conditions) | `policy.py:124-155` | Relax RSI/ATR/volume thresholds; disable rejection candle & EMA gate |
| P1 | Unlimited token approval | `uniswap_v3.py:~159` | Approve exact amount |
| P1 | On-chain safety disabled on RPC fail | `runner.py:~270` | Default to HOLD |
| P2 | Mode switch corrupts paper portfolio | `runner.py:~213` | Always update paper_portfolio |
| P2 | shallow_min_usdc_pct too high | `policy.py:145` | Lower to 0.15 |
| P2 | max_trades_per_day too low | `policy.py:133` | Raise to 8 |
| P2 | Swing not wired into legacy main | `main.py:~65` | Add swing runner to loop or document launch requirement |
| P3 | Emergency DD too loose | `policy.py:~85` | Lower to 15% |

---

*Report generated from direct source audit of `src/accumulator_swing/policy.py`, `src/accumulator_swing/runner.py`, `src/execution/uniswap_v3.py`, `src/mcp_agent/risk_agent.py`, `src/mcp_agent/coordinator.py`, `src/config.py`, `src/main.py`.*
