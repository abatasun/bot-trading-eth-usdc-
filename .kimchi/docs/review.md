# P0 Fixes — Review (Follow-up)

**Date:** 2026-06-24
**Verdict:** APPROVED

## Checklist

| Item | Status |
|------|--------|
| No `2**256-1` in uniswap_v3.py | ✓ |
| approve_weth uses `amount` (line 163) | ✓ |
| approve_usdc uses `amount` (line 182) | ✓ |
| SwingPolicyState has `daily_pnl_usdc` (policy.py:311) | ✓ |
| SwingPolicyState has `last_pnl_reset_date` (policy.py:312) | ✓ |
| Settings has `swing_max_daily_loss_usd` (config.py:61) | ✓ |
| Settings has `swing_min_usdc_reserve_pct` (config.py:62) | ✓ |
| `_pre_trade_risk_check` exists (runner.py:81) | ✓ |
| Helper signature is keyword-only (`*,`) | ✓ |
| Helper has all 5 checks (daily loss, freq, gas, USDC, ETH) | ✓ |
| TelegramNotifier.warn exists (telegram.py:50) | ✓ |
| tests/execution/test_uniswap_v3_approval.py exists (3 async tests) | ✓ |
| tests/accumulator_swing/test_risk_check.py exists (6 sync tests) | ✓ |
| All files compile (`py_compile` ALL_OK) | ✓ |
| All 9 new tests pass (`pytest -q`) | ✓ |

## Issues

### Critical
(none)

### High
(none)

### Notes
- `_pre_trade_risk_check` (runner.py:81) is keyword-only with `*`; signature matches spec (`state, snap, is_buy, usd_to_spend, eth_to_sell, price, log_path, settings`). Returns `tuple` (annotation is unparameterized rather than `tuple[bool, str]` from the plan docstring — stylistic, not a bug).
- Five checks are all present and ordered correctly: (1) daily loss via `state.policy_state.daily_pnl_usdc`, (2) trade frequency > 30 in last 7 days from CSV with defensive `try/except` on the whole block plus per-row `ValueError` catch, (3) gas reserve via `snap.eth_balance < settings.min_eth_for_gas`, (4) USDC floor on BUY only, (5) ETH reserve on SELL only.
- Missing-log-path handling: helper guards with `if log_path and Path(log_path).exists():` then wraps the whole frequency block in `try/except Exception: pass`. Both layers protect against the absPath/missing-file case. `Path` is imported at module level (runner.py:35), so no NameError risk.
- PnL update logic is correctly wired into both live paths (SELL: runner.py:332-335; BUY: runner.py:393-396) with daily reset on UTC date change — matches plan 2c verbatim.
- `tg.warn` is called from both blocked-trade branches (SELL:316, BUY:378) as the plan requires.
- Plan overview mentions "halt if > 3× baseline" but the concrete spec (Chunk 2, "CSV date parsing — exact specification", item 6) explicitly says fixed `count > 30`. Implementation matches the concrete spec.
- Test coverage: `test_uniswap_v3_approval.py` covers exact-amount + skip-when-already-approved for both WETH and USDC (3 async tests). `test_risk_check.py` covers daily loss, USDC floor (buy-block + sell-skip), ETH floor (sell-block), frequency overflow with `tmp_path` CSV, and normal-trade pass (6 tests). Suite runs in 1.48s with no failures.
- Compile check clean across all 5 touched modules; no stale `2**256-1` anywhere in `uniswap_v3.py`.
