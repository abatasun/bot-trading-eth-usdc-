# Step 3 Audit: Risk-Management Integration & Coordinator Gating

## File Inventory

| File | Lines | Purpose |
|------|-------|---------|
| `src/mcp_agent/risk_agent.py` | 464 | RiskManagerAgent — allocation, daily loss, frequency, ETH reserve checks |
| `src/mcp_agent/coordinator.py` | 480 | AgentCoordinator — signal routing, conflict resolution, halt broadcast |
| `src/config.py` | 470 | Settings — swing-specific thresholds and limits |
| `src/mcp_agent/migration.py` | 280 | MigrationManager — EXECUTION_MODE, dual-mode state sync |
| `src/mcp_agent/accumulator_agent.py` | 370 | AccumulatorAgent — signal handler, risk confirmation, trade execution |
| `src/mcp_agent/main.py` | 340 | MCP entry point — wires coordinator, agents, wallet |
| `src/mcp_agent/models.py` | 280 | SignalPayload, RiskDecision, CoordinatorState, AgentState |
| `src/accumulator_swing/policy.py` | 620 | SwingPolicyState, evaluate(), commit() |
| `src/accumulator_swing/runner.py` | 400 | run_loop(), _tick(), paper/live execution |

---

## A. PERMISSIVE FALLBACKS — risk_agent.py

### [CRITICAL] PF-1: check_allocation_limits() allows when portfolio value unknown

**File:** `src/mcp_agent/risk_agent.py`
**Lines:** 295–315
**Default return when data missing:** `True` (ALLOWS trade)

```python
async def check_allocation_limits(
    self, strategy: str, amount: float
) -> bool:
    limit = self._config.allocation_limits.get(strategy.lower(), 1.0)

    if self._total_portfolio_value <= 0:       # ← PERMISSIVE
        # Cannot compute allocation without portfolio value
        return True                            # ← TRADE ALLOWED!
```

**Impact:** If `set_total_portfolio_value()` is never called (or called with 0), allocation enforcement is completely bypassed. The accumulator could theoretically use 100% of the portfolio in a single tranche.

**Also:** The `amount` parameter passed from `confirm_trade()` at line 261 is always `0.0`:
```python
allocation_ok = await self.check_allocation_limits(strategy, 0.0)
```
This means the projected allocation equals the current allocation — it never actually checks if the trade **would** breach the limit, only if the **current** allocation already breaches it.

---

### [CRITICAL] PF-2: check_daily_loss_limit() allows when midnight portfolio value unknown

**File:** `src/mcp_agent/risk_agent.py`
**Lines:** 317–335

```python
async def check_daily_loss_limit(self) -> bool:
    if self._portfolio_value_at_midnight <= 0:   # ← PERMISSIVE
        # Cannot compute loss percentage without reference value
        return True                              # ← LOSS CHECK BYPASSED
```

**Impact:** If `set_portfolio_value_at_midnight()` is not called before the first trading day (or on a fresh restart), the 5% daily loss halt never fires. An account could lose 50% in a single session without triggering the halt.

**Severity:** CRITICAL for fund safety.

---

### [CRITICAL] PF-3: check_gas_cost() allows when ETH price unknown

**File:** `src/mcp_agent/risk_agent.py`
**Lines:** 337–355

```python
async def check_gas_cost(self, estimated_gas_eth: float) -> bool:
    if self._eth_price_usdc <= 0:              # ← PERMISSIVE
        logger.warning("ETH price not set, cannot evaluate gas cost.")
        return True                            # ← TRADE ALLOWED AT ANY GAS COST
```

**Note:** `check_gas_cost()` is **never called** inside `confirm_trade()`. The 5-checks sequence in `confirm_trade()` (lines 230–298) does NOT include gas cost validation. This is a dead code path for trade confirmation, though gas cost is validated in the swing runner's CostModel separately.

---

### [HIGH] PF-4: check_trade_frequency() allows when insufficient history

**File:** `src/mcp_agent/risk_agent.py`
**Lines:** 357–394

```python
async def check_trade_frequency(self) -> bool:
    ...
    hours_in_period = 7 * 24  # 168 hours
    if hours_in_period <= 0:
        return True                                  # ← early return (edge case)
    
    avg_hourly = len(seven_day_trades) / hours_in_period
    threshold = avg_hourly * self._config.frequency_anomaly_multiplier

    if threshold > 0 and current_hour_count > threshold:  # ← threshold==0 bypass
        ...
        return False
    return True
```

The early return `hours_in_period <= 0` is a mathematical impossibility (always 168) but the `threshold > 0` guard is meaningful: if `avg_hourly = 0` (no historical trades), then `threshold = 0` and any number of trades in the current hour would pass. On day 1 of a fresh run, frequency anomaly detection is completely disabled.

---

### [HIGH] PF-5: No environment-variable override for risk thresholds

**File:** `src/mcp_agent/risk_agent.py`

These thresholds are hardcoded in `RiskConfig` with no corresponding `os.getenv()` read:

| Field | Hardcoded Default | Missing ENV Override |
|-------|------------------|---------------------|
| `daily_loss_threshold` | `0.05` (5%) | None |
| `frequency_anomaly_multiplier` | `3.0` | None |
| `min_eth_reserve` | `0.01 ETH` | None |
| `max_gas_usdc` | `5.0 USDC` | ENV exists but defined in `RiskConfig` fields |

Note: `RiskConfig.from_env()` reads `RISK_DAILY_LOSS_THRESHOLD`, `RISK_MAX_GAS_USDC`, etc. only from the field defaults, but those are class-level defaults, not `os.getenv()` calls. The `from_env()` method DOES properly read from env vars at lines 80–95. So this item is PARTIALLY mitigated — env overrides exist.

---

## B. COORDINATOR GATING & PRIORITY ISSUES

### [CRITICAL] PR-1: HOLD signal from coordinator silently discards accumulator BUY

**File:** `src/mcp_agent/coordinator.py`
**Lines:** 300–345 (route_signal), 365–400 (conflict resolution)

**The conflict detection logic** at lines 376–385:

```python
def _detect_conflicts(self) -> list[SignalPayload]:
    ...
    has_buy = "buy" in actions
    has_sell = "sell" in actions
    has_hold = "hold" in actions

    if (has_buy and has_sell) or ((has_buy or has_sell) and has_hold):  # ← BUY+HOLD=CONFLICT
        return signals
    return []
```

**The conflict resolution** at lines 401–440:

```python
def resolve_conflict(self, signals: list[SignalPayload]) -> SignalPayload | None:
    ...
    def get_priority(signal: SignalPayload) -> int:
        source_lower = signal.source_agent.lower()
        if "risk" in source_lower:
            return AGENT_PRIORITY["risk_manager"]   # ← 3
        elif "bottom" in source_lower:
            return AGENT_PRIORITY["bottom_detector"] # ← 2
        elif "accumulator" in source_lower:
            return AGENT_PRIORITY["accumulator"]    # ← 1
        return 0

    sorted_signals = sorted(signals, key=get_priority, reverse=True)
    winner = sorted_signals[0]  # ← highest priority wins
```

**Scenario causing excessive HOLD:**
1. Accumulator emits BUY signal → routed to coordinator
2. Coordinator's broadcast_halt() fires within 2 seconds (e.g., ETH reserve low, daily loss breach)
3. Coordinator emits HOLD signal → added to `_recent_signals`
4. `_detect_conflicts()` detects BUY vs HOLD → triggers resolution
5. `resolve_conflict()` picks HOLD from "coordinator" (matched by `"risk"` substring) with priority 3
6. BUY from accumulator (priority 1) is silently discarded
7. **Result: HOLD even though policy said BUY**

**Key observation:** The coordinator does NOT have "coordinator" as its source_agent string in the HOLD signal — it uses `"source_agent": "coordinator"` in the halt payload (line 341), but the coordinator's own signals don't come through `route_signal()`; they call `broadcast_halt()` directly which populates `_recent_signals` manually.

Actually, `broadcast_halt()` at lines 330–355 creates halt signals with `source_agent="coordinator"` and adds them to `_signal_handlers` individually, NOT to `_recent_signals`. So the HOLD signal from coordinator is NOT in the conflict detection buffer unless...

Wait: re-reading carefully. `_recent_signals` is only appended in `route_signal()` at line 297. `broadcast_halt()` does NOT add to `_recent_signals`. So coordinator HOLDs do NOT trigger conflict detection against accumulator signals through the standard path.

However, the coordinator's `route_signal()` can route a HOLD from ANY source agent (e.g., from the bottom detector if it outputs a HOLD), and that HOLD would be detected as conflicting with a BUY from the accumulator. Since the coordinator is also the routing layer, if ANY agent sends a HOLD within 2 seconds of an accumulator BUY, that BUY will be discarded.

**More critically:** The coordinator also has its own halt state (`_state.halt_active`). When the coordinator broadcasts a halt (lines 325–355), it sends HOLD signals to ALL registered signal handlers including the accumulator. When the accumulator receives this HOLD in `handle_signal()` (line 160), it sets `self._halted = True` and discards all subsequent buy/sell signals. This is a hard block, not a conflict-resolution scenario.

---

### [HIGH] PR-2: Silent signal discard when no route target found

**File:** `src/mcp_agent/coordinator.py`
**Lines:** 325–328

```python
if target is None:
    logger.warning(
        "No route target for signal from '%s'", source
    )
    self.save_state()
    return    # ← signal silently discarded, source agent NOT notified
```

If `_determine_route_target()` returns None (e.g., unknown source agent), the signal is silently dropped. No retry, no notification back to the source. This could cause accumulator BUY signals to be lost if the routing configuration is wrong.

---

### [HIGH] PR-3: risk_manager confirmation timeout causes silent signal discard

**File:** `src/mcp_agent/accumulator_agent.py`
**Lines:** 155–190

```python
async def _process_trade_signal(self, signal: SignalPayload) -> TransactionResult | None:
    ...
    try:
        risk_decision = await asyncio.wait_for(
            self._risk_manager.confirm_trade(signal),
            timeout=self._config.risk_confirmation_timeout,  # 5 seconds
        )
    except asyncio.TimeoutError:
        self._signals_discarded_timeout += 1
        logger.warning(
            "Risk confirmation TIMEOUT (%.1fs) for %s signal — signal discarded",
            self._config.risk_confirmation_timeout,
            signal.action,
        )
        return None
```

If `risk_manager` is None (not wired in the constructor), the signal is immediately discarded with an error log. But more importantly: even when `risk_manager` is properly wired, a slow `confirm_trade()` call (e.g., if the ETH reserve check is awaiting a wallet query) will cause the signal to be discarded after 5 seconds. The policy's 12-hour cooldown will still advance even though the trade wasn't executed — the tranche counter is only incremented in `commit()`, which is called only after execution. So a 5-second timeout could result in the policy re-emitting the same BUY signal on the next tick, without incrementing the tranche counter.

---

### [MEDIUM] PR-4: Risk agent's allocation check called with amount=0.0

**File:** `src/mcp_agent/risk_agent.py`
**Line:** 261

```python
allocation_ok = await self.check_allocation_limits(strategy, 0.0)
```

The projected allocation check never adds the trade amount. Even if portfolio value is known, the allocation check only verifies the CURRENT position is within limits — it doesn't verify whether the pending trade would push it over. A large tranche trade (35% of USDC → ETH) would pass allocation check if the current ETH allocation is below 60%, but might push total portfolio into an inappropriate risk profile.

---

## C. MIGRATION & ROUTING DISABLEMENT CHECKS

### [CRITICAL] RG-1: main.py does NOT use swing accumulator — only PullbackTrendStrategy

**File:** `src/main.py`
**Lines:** 65–130

```python
strat = PullbackTrendStrategy(settings)      # ← Only this strategy
risk = RiskManager(settings)                 # ← Legacy RiskManager, NOT RiskManagerAgent
...
sig = strat.evaluate(c1, c4, gas_gwei=gas_gwei)
...
if sig.should_buy and risk.can_open() and not risk.in_cooldown():
    # Entry logic
```

The main.py loop is entirely separate from the MCP agent infrastructure:
- Uses `src/strategy/eth_usdc_pullback.py` (PullbackTrendStrategy), NOT `accumulator_swing/policy.py`
- Uses `src/risk/manager.py` (legacy RiskManager), NOT `src/mcp_agent/risk_agent.py` (RiskManagerAgent)
- Does NOT use `AgentCoordinator`, `AccumulatorAgent`, or any MCP signal routing
- Does NOT call `accumulator_swing_cli.py` or `accumulator_swing/runner.py`

**Finding:** The swing accumulation bot is NOT executed from `main.py`. It runs as a completely separate process via `accumulator_swing_cli.py` or `accumulator_swing/runner.py`. There is no shared state between the main.py loop and the swing runner unless both write to `logs/accumulator_state.json`.

---

### [HIGH] RG-2: Swing runner does NOT use MCP risk_agent or coordinator

**File:** `src/accumulator_swing/runner.py`
**Lines:** 250–320 (`_tick()` function)

The swing runner's `_tick()` calls:
1. `evaluate()` from `accumulator_swing/policy.py` directly
2. `_exec_paper()` or `_exec_live()` for execution
3. `save_state()` to persist

It does **NOT**:
- Route signals through `AgentCoordinator.route_signal()`
- Request risk confirmation from `RiskManagerAgent`
- Participate in the coordinator's conflict resolution window

The policy's own risk checks are used instead:
- `emergency_dd_pct` (25%) via `state.equity_peak_usd` tracking
- `max_trades_per_day` (4) via `state.trade_count_by_day`
- `min_trade_usd` / `min_trade_eth` minimum size checks
- On-chain safety via `OnchainAggregator` (but can fail silently — see RG-3)

**Impact:** The swing runner is a standalone system that shares the state file with the MCP accumulator agent, but has independent risk logic. Risk parameters (allocation limits, daily loss threshold, frequency anomaly) from `risk_agent.py` are NEVER applied to swing trades.

---

### [MEDIUM] RG-3: On-chain safety bypasses in paper mode

**File:** `src/accumulator_swing/runner.py`
**Lines:** 270–285

```python
try:
    from web3 import AsyncWeb3 as _AW3
    _w3 = _AW3(_AW3.AsyncHTTPProvider(settings.rpc_http_url))
    onchain_agg = OnchainAggregator(_w3, settings.pool_address)
    logger.info("On-chain data sources enabled for paper mode")
except Exception as e:
    logger.info("On-chain data sources disabled in paper mode: %s", e)
    onchain_agg = None     # ← ALL safety checks skipped
```

If RPC is unavailable or Web3 import fails, `onchain_agg = None`. In `policy.evaluate()` at lines 285–295:
```python
if onchain_context and cfg.onchain_enabled and onchain_context.is_available:
    # on-chain safety checks
```
Since `onchain_context` will be None, ALL on-chain safety checks are skipped: thin liquidity blocking, price deviation blocking, whale sentiment gating. The bot trades purely on candlestick data without whale/liquidity safety nets.

---

### [LOW] RG-4: MCP EXECUTION_MODE defaults to "legacy"

**File:** `src/mcp_agent/migration.py`
**Lines:** 68–78

```python
@property
def execution_mode(self) -> Literal["legacy", "mcp", "dual"]:
    mode = os.environ.get("EXECUTION_MODE", "legacy").strip().lower()
    if mode not in VALID_EXECUTION_MODES:
        raise ValueError(...)
    return mode
```

Default `EXECUTION_MODE = "legacy"`. In `src/mcp_agent/main.py` at lines 32–40:
```python
if mode == "legacy":
    logger.info("Legacy mode selected. Use existing batch files.")
    sys.exit(0)    # ← MCP agent server exits immediately
```

If `EXECUTION_MODE` is unset or invalid, the MCP agent server exits and falls back to main.py's pullback strategy. This is not a disablement of the swing bot per se, but it means the MCP infrastructure (coordinator, risk_agent, accumulator_agent) never starts.

---

## D. CONFIG DEFAULTS — EXCESSIVE RESTRICTIVENESS

**File:** `src/config.py`

| Parameter | Default | Assessment |
|-----------|---------|-----------|
| `swing_max_trades_per_day` | 4 | Too restrictive. A full euphoria→panic cycle can have 3 SELL tranches + 3 BUY tranches = 6 trades. Hard limit of 4 could prevent completion of a cycle. |
| `swing_emergency_dd_pct` | 25.0% | Too loose. A 25% drawdown from peak is catastrophic for most portfolios. Standard stop-loss is 5-10%. This only triggers after major capital destruction. |
| `swing_buy_rsi_max` | 30.0 | Appropriately conservative for deep panic buys. |
| `swing_sell_rsi_min` | 75.0 | Appropriately conservative for euphoric sells. |
| `swing_bearish_block_buy` | False | Correctly defaults to false (bear market buys still allowed, just with smaller size). |
| `swing_bull_block_sell` | False | Default OFF to preserve backward compatibility, but the walk-forward data shows +22.8pp improvement with BTC overbought block. |
| `swing_btc_block_sell_overbought` | False | Default OFF. Walk-forward shows +22.8pp mean and +30.8pp min-fold improvement. |
| `swing_enable_shallow_buy` | True | Correctly default ON — prevents being stuck in USDC during trending rallies. |
| `swing_shallow_rsi_max` | 42.0 | Relatively tight; combined with cooldown 18h and max 4 tranches, is reasonable. |
| `RISK_DAILY_LOSS_THRESHOLD` | 0.05 (5%) | Appropriate for swing trading. |
| `RISK_FREQUENCY_ANOMALY_MULTIPLIER` | 3.0 | Appropriate. |

**Specific excessive-restriction finding:** `swing_max_trades_per_day = 4` — A single complete swing cycle (sell 3 tranches + buy 3 tranches) requires 6 trades minimum. With this limit, if the trader sells 3 tranches on day 1 and then market reverses on day 2, only 1 buy can execute before the daily limit is hit. Subsequent buys must wait until the next UTC day, potentially missing the bottom.

---

## E. PRIORITY MECHANICS — DETAILED MAPPING

**Priority hierarchy** (`coordinator.py` lines 35–40):
```python
AGENT_PRIORITY: dict[str, int] = {
    "risk_manager": 3,      # Highest
    "bottom_detector": 2,
    "accumulator": 1,       # Lowest
}
```

**Conflict resolution window:** 2.0 seconds (`CONFLICT_WINDOW = 2.0`, line 30)

**Signal relay deadline:** 0.5 seconds (`SIGNAL_RELAY_DEADLINE = 0.5`, line 27)

**How signals flow through coordinator** (`main.py` lines 130–170):
1. `bottom_agent` detects bottom → fires `_signal_callback(signal, "bottom_detector")`
2. Callback calls `coordinator.route_signal(signal, source="bottom_detector", target="accumulator")`
3. Coordinator adds signal to `_recent_signals`, runs conflict detection
4. If no conflict, routes to `accumulator_agent.handle_signal(signal)`
5. Accumulator calls `risk_manager.confirm_trade(signal)` with 5s timeout
6. If approved, executes trade

**Accumulator's own signal generation:** The accumulator agent does NOT generate its own swing signals. The `accumulator_swing/runner.py` generates signals independently (via `policy.evaluate()`) and executes them directly. The `AccumulatorAgent` in `mcp_agent/accumulator_agent.py` only handles signals routed from the bottom detector.

**The critical gap:** The MCP infrastructure (coordinator + risk_agent + accumulator_agent) is designed for a bottom_detector → accumulator → risk_manager flow, but the actual swing accumulation runs as a standalone runner that bypasses this entire chain. The two systems are architecturally disconnected.

---

## F. SWING POLICY BUY/SELL CONDITIONS — DOCUMENTED

### BUY (Re-accumulation) — `accumulator_swing/policy.py`, evaluate() function

**Deep BUY conditions (all must be true):**
```
rsi(1H) <= swing_buy_rsi_max          (default: 30)
dist_ema(1H) <= swing_buy_dist_ema_pct (default: -3.0%)
atr_spike_ratio in [1.5, 3.5]         (panic confirmed, not flash-crash)
vol_spike >= swing_buy_volume_recovery (default: 1.2× MA20)
bullish_rejection candle == True       (if swing_buy_require_rejection=True)
dist_ema < swing_buy_block_above_ema_pct (default: 8.0% — anti-FOMO)
EMA50(1H) > EMA200(1H)                 (unless swing_buy_disable_ema_gate=True)
Not in bearish 4H regime               (or swing_bearish_block_buy=True → hard block)
Cooldown elapsed >= swing_buy_cooldown_hours (default: 12h)
Tranches used < swing_buy_max_tranches (default: 3)
Daily trades < swing_max_trades_per_day (default: 4)
Equity DD < swing_emergency_dd_pct     (default: 25%)
```

**Shallow BUY conditions (all must be true, in addition to max_trades and emergency_dd):**
```
swing_enable_shallow_buy == True
state.last_sell_ts is not None         (must have sold first)
rsi(1H) <= swing_shallow_rsi_max       (default: 42)
dist_ema <= swing_shallow_dist_ema_pct  (default: -1.0%)
vol_spike >= swing_shallow_volume_min   (default: 0.8×)
USDC/equity >= swing_shallow_min_usdc_pct (default: 30%)
Not in bearish 4H regime               (is_bullish_4h is not False)
Cooldown >= swing_shallow_cooldown_hours (default: 18h)
Tranches < swing_shallow_max_tranches   (default: 4)
```

### SELL (Distribution) — `accumulator_swing/policy.py`, evaluate() function

**Conditions (all must be true):**
```
rsi(1H) >= swing_sell_rsi_min          (default: 75)
close > upper_Bollinger_Band(1H)        (period 20, k 2.0)
vol_spike >= swing_sell_volume_spike    (default: 1.5× MA20)
dist_ema >= swing_sell_dist_ema_pct     (default: +6.0%)
atr_spike_ratio <= swing_sell_block_atr_spike (default: 2.5 — block if panic)
Cooldown >= swing_sell_cooldown_hours   (default: 12h)
Tranches < swing_sell_max_tranches      (default: 3)
```

**Conditional SELL blocks (opt-in via .env):**
```
NOT (swing_bull_block_sell AND strong_bull_4h)     # close > EMA200×1.05 AND EMA100>EMA200
NOT (swing_mtf_block_sell_1d_parabolic AND 1D parabolic)  # 1D close > EMA50×1.10
NOT (swing_btc_block_sell_overbought AND BTC RSI >= 70)
NOT (onchain whale_sentiment > 0.3)               # bullish whales → block sell
```

---

## G. SEVERITY SUMMARY TABLE

| ID | Category | File:Line | Issue | Severity | Fund Safety |
|----|----------|-----------|-------|----------|-------------|
| PF-1 | Permissive fallback | risk_agent.py:300 | `total_portfolio_value <= 0` → allows trade | CRITICAL | Yes |
| PF-2 | Permissive fallback | risk_agent.py:319 | `portfolio_value_at_midnight <= 0` → allows trade | CRITICAL | Yes |
| PF-3 | Dead code | risk_agent.py:339 | `check_gas_cost()` never called in `confirm_trade()` | HIGH | Partial |
| PF-4 | Permissive fallback | risk_agent.py:381 | Zero historical trades → frequency check bypassed | HIGH | Yes |
| PF-5 | Missing override | risk_agent.py:53-70 | Hardcoded `frequency_anomaly_multiplier=3.0`, `daily_loss_threshold=0.05` no ENV | MEDIUM | No |
| PR-1 | Silent override | coordinator.py:376-440 | HOLD within 2s of BUY → BUY silently discarded | HIGH | Yes |
| PR-2 | Silent discard | coordinator.py:325-328 | Unknown source → signal dropped without notification | HIGH | No |
| PR-3 | Timeout discard | accumulator_agent.py:163-175 | 5s risk timeout → signal discarded, cooldown not advanced | CRITICAL | Yes |
| PR-4 | Undercheck | risk_agent.py:261 | `check_allocation_limits(strategy, 0.0)` — trade amount ignored | HIGH | Yes |
| RG-1 | Architecture gap | main.py:65-130 | main.py uses PullbackTrendStrategy, NOT swing policy | HIGH | No |
| RG-2 | Risk bypass | runner.py:250-320 | Swing runner bypasses MCP risk_agent and coordinator entirely | CRITICAL | Yes |
| RG-3 | Safety bypass | runner.py:270-285 | RPC failure → on-chain safety disabled | HIGH | Yes |
| RG-4 | Mode default | migration.py:70 | `EXECUTION_MODE=legacy` → MCP agents never start | MEDIUM | No |
| CFG-1 | Over-restriction | config.py:130 | `max_trades_per_day=4` prevents complete swing cycle | MEDIUM | No |
| CFG-2 | Loose threshold | config.py:131 | `emergency_dd_pct=25.0` — too late to be useful | HIGH | Yes |

---

## H. ROOT CAUSE ANALYSIS — EXCESSIVE HOLD STATES

The primary cause of excessive HOLD states is NOT a single bug but a combination of:

1. **Architectural disconnection (RG-2):** The swing runner runs as a standalone process that evaluates `policy.evaluate()` directly, bypassing the MCP agent infrastructure entirely. The coordinator and risk_agent are not involved in swing signal generation or confirmation. This means the "excessive HOLD" must be caused by the swing policy itself being too restrictive, not by coordinator or risk_agent interference.

2. **Policy-level over-filtering:** Multiple stacked filters in `policy.evaluate()` combine to produce HOLD conditions. The most restrictive filters:
   - `atr_spike in [1.5, 3.5]` — a narrow band that excludes both low-volatility and extreme-crash scenarios
   - `vol_spike >= 1.2` — requires volume confirmation on every buy
   - `swing_buy_disable_ema_gate=False` by default (meaning gate IS active) — requires EMA50 > EMA200 in 1H
   - Bottom detector boost only activates when `bottom_score >= 0.3` and the feature is enabled

3. **No environment override for policy parameters:** The policy config is built from Settings at import time. There's no runtime way to loosen RSI thresholds without code changes.

4. **5-second risk confirmation timeout (PR-3):** If the swing runner somehow routes through the accumulator_agent (e.g., via MCP server), a slow `confirm_trade()` call will discard the signal and the tranche counter won't advance, causing repeated BUY signals on every tick until the timeout expires.

---

## I. RECOMMENDED FIXES (Priority Order)

1. **[CRITICAL] Fix PF-1 and PF-2:** Both permissive fallbacks should return `False` (block trade) when data is missing, not `True`. Add a `strict_mode` config flag to optionally allow the current behavior during warm-up.
2. **[CRITICAL] Fix PR-3:** Add tranche counter increment on signal receipt (not just on execution) so that repeated timeout-discarded signals don't get re-emitted infinitely. Or increase timeout to 10s.
3. **[CRITICAL] Address RG-2:** Either (a) wire the swing runner through the MCP coordinator for unified risk management, or (b) clearly document that the swing runner is a standalone system with its own risk logic.
4. **[HIGH] Fix PR-4:** Pass the actual trade amount to `check_allocation_limits()`, not `0.0`.
5. **[HIGH] Address RG-3:** Make on-chain aggregator failure FATAL in live mode rather than silently disabling safety checks.
6. **[MEDIUM] Relax CFG-1:** Increase `swing_max_trades_per_day` to 8 or make it a runtime config.
7. **[MEDIUM] Tighten CFG-2:** Reduce `swing_emergency_dd_pct` from 25% to 10% for more timely protection.
8. **[LOW] Add PR-2 fix:** When no route target is found, emit a warning signal back to the source agent.