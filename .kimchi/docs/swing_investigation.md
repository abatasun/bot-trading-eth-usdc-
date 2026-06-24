# Swing Accumulator Bot Investigation

## Section 1: Threshold Inventory

| Setting Name | Current Default Value (policy.py) | Line in policy.py | .env Override |
|--------------|-----------------------------------|-------------------|---------------|
| buy_rsi_max | 35.0 | 148 | **28** (SWING_BUY_RSI_MAX=28) |
| buy_atr_spike_min | 1.0 | 149 | **1.0** (SWING_BUY_ATR_SPIKE_MIN=1.0) |
| buy_atr_spike_max | 4.5 | 150 | **5.0** (SWING_BUY_ATR_SPIKE_MAX=5.0) |
| buy_volume_recovery | 0.9 | 151 | NOT SET (default 0.9) |
| buy_require_rejection | False | 152 | **false** (SWING_BUY_REQUIRE_REJECTION=false) |
| buy_disable_ema_gate | True | 222 | **true** (SWING_BUY_DISABLE_EMA_GATE=true) |
| shallow_min_usdc_pct | 0.15 | 167 | NOT SET (default 0.15) |
| max_trades_per_day | 8 | 172 | **8** (SWING_MAX_TRADES_PER_DAY=8) |
| buy_cooldown_hours | 12.0 | 155 | **4** (SWING_BUY_COOLDOWN_HOURS=4) |
| sell_cooldown_hours | 12.0 | 134 | **12** (SWING_SELL_COOLDOWN_HOURS=12) |
| enable_shallow_buy | True | 157 | **true** (SWING_ENABLE_SHALLOW_BUY=true) |
| shallow_rsi_max | 42.0 | 158 | **44** (SWING_SHALLOW_RSI_MAX=44) |
| shallow_dist_ema_pct | -1.0 | 159 | **-0.8** (SWING_SHALLOW_DIST_EMA_PCT=-0.8) |
| shallow_tranche_pct | 0.20 | 160 | **0.18** (SWING_SHALLOW_TRANCHE_PCT=0.18) |
| shallow_max_tranches | 4 | 161 | **6** (SWING_SHALLOW_MAX_TRANCHES=6) |
| shallow_cooldown_hours | 18.0 | 162 | **10** (SWING_SHALLOW_COOLDOWN_HOURS=10) |

---

## Section 2: BUY Gate Logic (in order, from `evaluate()` function ~line 450)

1. **Line 467-468** - Daily trade limit: `state.trades_today(last_ts) >= cfg.max_trades_per_day` → HOLD if max reached
2. **Line 478** - USDC balance check: `usdc_balance > cfg.min_trade_usd` (default $50)
3. **Line 479-483** - Required indicators not NaN: `rsi_val`, `dist_ema`, `atr_spike`, `vol_spike`, `e50_val`
4. **Line 485** - Cooldown OK: `_hours_since(last_ts, state.last_buy_ts) >= cfg.buy_cooldown_hours` (4h from .env)
5. **Line 486** - Tranche OK: `state.buy_tranches_used < cfg.buy_max_tranches` (default 3)
6. **Line 491** - RSI oversold: `rsi_val <= effective_buy_rsi` (28 from .env, or 35 relaxed by bottom detector)
7. **Line 492** - Below mean: `dist_ema <= cfg.buy_dist_ema_pct` (-3% default, price 3% below EMA50)
8. **Line 493** - ATR panic band: `cfg.buy_atr_spike_min <= atr_spike <= cfg.buy_atr_spike_max` (1.0–5.0 from .env)
9. **Line 494** - Volume recovery: `vol_spike >= cfg.buy_volume_recovery` (0.9 default)
10. **Line 495** - Rejection candle: `(not cfg.buy_require_rejection) or rejection_now` (False from .env → always passes)
11. **Line 496** - Anti-FOMO: `dist_ema < cfg.buy_block_above_ema_pct` (8% default, not parabolic)
12. **Line 501-503** - EMA gate: `cfg.buy_disable_ema_gate or e200_val is None or e50_val > e200_val` (True from .env → BYPASSED)
13. **Line 505** - Bearish 4H throttle: if `is_bullish_4h is False` and `cfg.bearish_block_buy` → BLOCK (default False, so size reduced 0.4x)
14. **Line 516-523** - On-chain whale block: whale_sentiment < -0.3 → BLOCK
15. **Line 525-532** - On-chain bullish score block: onchain_bullish_score < -0.5 → BLOCK

**Shallow Buy** (fallback, lines 545-578): Only if `last_sell_ts is not None` (must have sold first), USDC ratio >= 15%, RSI <= 44, dist_ema <= -0.8%, vol_spike >= 0.8, not parabolic, not bearish 4H, cooldown 10h, max 6 tranches.

---

## Section 3: Why 0 Trades — Diagnosis

The bot has **0 ETH and 6000 USDC** (paper portfolio), so it can only BUY, never SELL. The main BUY requires **RSI ≤ 28** (from .env override, stricter than policy default of 35) **AND** price **≥3% below EMA50** **AND** ATR spike in **[1.0, 5.0]** **AND** volume recovery **≥0.9x MA20** — all on the same closed 1H bar. With RSI at 28, the market must be deeply oversold; such confluences are rare. The logs show only 2 BUY signals in 50 ticks (ticks 2, 41, 42), but they likely failed execution due to minimum trade size ($50) or the on-chain whale/bullish score blocks (lines 516-532). The shallow buy is **disabled** because `last_sell_ts is None` — the bot never sold (started with 0 ETH), so the fallback never activates.

---

## Section 4: Comparison to REPORT.md Recommendations

| Setting | REPORT.md Recommended | Current (policy.py default) | Current (.env effective) | Status |
|---------|----------------------|----------------------------|--------------------------|--------|
| buy_rsi_max | 35 | 35.0 | **28** | **STILL_NEEDS_FIX** (env overrides to stricter 28) |
| atr_spike band | [1.0, 4.5] | [1.0, 4.5] | **[1.0, 5.0]** | **FIXED** (max widened to 5.0 via .env) |
| volume_recovery_mult | 0.9 | 0.9 | 0.9 (default) | **FIXED** (matches) |
| buy_require_rejection | False | False | **false** | **FIXED** (matches) |
| buy_disable_ema_gate | True | True | **true** | **FIXED** (matches) |
| shallow_min_usdc_pct | 0.15 | 0.15 | 0.15 (default) | **FIXED** (matches) |
| max_trades_per_day | 8 | 8 | **8** | **FIXED** (matches) |

**Critical Gap:** `buy_rsi_max` in .env is **28** vs recommended **35** — this is the tightest gate and likely the primary bottleneck. The policy.py default (35) already matches the recommendation, but the .env override makes it stricter.

**Additional Issue:** Shallow buy requires `last_sell_ts is not None` (line 548), meaning it **never triggers on first run** with 0 ETH. The bot cannot "bootstrap" into a position without a deep panic (RSI≤28) event.
