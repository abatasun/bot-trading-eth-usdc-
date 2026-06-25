# Design Document

## Introduction

This document describes the technical design for the RSI Divergence Trading Bot feature. The bot integrates into the existing ETH/USDC Base trading bot project as a new strategy module (`src/rsi_divergence/`) following the same architectural patterns as `accumulator_swing` — a policy module for signal logic, a runner for the trading loop, and a state store for persistence.

## Architecture Overview

The RSI Divergence Bot is structured as four main components:

1. **RSI Divergence Detector** (`src/rsi_divergence/detector.py`) — Pure computation module: RSI calculation, pivot detection, divergence signal emission.
2. **Divergence Bot Runner** (`src/rsi_divergence/runner.py`) — Orchestrates the 5-minute evaluation loop, coordinates data fetching, signal detection, and swap execution.
3. **State Store** (`src/rsi_divergence/state_store.py`) — Atomic JSON persistence for position state, signal deduplication, and cooldown tracking.
4. **Configuration** (`src/rsi_divergence/config.py`) — Pydantic-settings model with `RSI_DIV_` prefix, validated ranges, and shared `.env` integration.

The bot reuses existing infrastructure:
- `src/execution/uniswap_v3.py` → `UniswapV3Executor` for live swaps
- `src/execution/paper_broker.py` → `PaperBroker` for paper mode simulation
- `src/data/ohlcv.py` → Extended `OHLCVClient` with 5m Binance support
- `src/infra/` → Telegram notification utilities

```
┌─────────────────────────────────────────────────────────────────┐
│                    rsi_divergence_cli.py                         │
│         (CLI entry: paper/live × run/tick/status/backtest)       │
└────────────────────────────┬────────────────────────────────────┘
                             │
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                     runner.py                                    │
│  ┌──────────┐  ┌──────────────┐  ┌────────────┐  ┌──────────┐  │
│  │ OHLCV    │  │  Detector    │  │  Executor  │  │  State   │  │
│  │ Fetcher  │→ │  (signals)   │→ │  (swap)    │→ │  Store   │  │
│  └──────────┘  └──────────────┘  └────────────┘  └──────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

## Component Design

### Component 1: RSI Divergence Detector

**File:** `src/rsi_divergence/detector.py`

**Responsibility:** Pure, stateless computation — takes OHLCV candle array, returns divergence signal or None.

**Interfaces:**

```python
@dataclass
class PivotPoint:
    index: int          # position in candle array
    timestamp: int      # UTC epoch seconds
    price: float        # high (for pivot high) or low (for pivot low)
    rsi: float          # RSI value at this candle

@dataclass
class DivergenceSignal:
    signal_type: Literal["bullish", "bearish"]
    price_pivot_1: PivotPoint   # older pivot
    price_pivot_2: PivotPoint   # newer pivot
    rsi_pivot_1: PivotPoint     # older RSI pivot
    rsi_pivot_2: PivotPoint     # newer RSI pivot

@dataclass
class DetectorResult:
    status: Literal["ok", "insufficient_data", "invalid_data"]
    signal: Optional[DivergenceSignal] = None
    rsi_current: Optional[float] = None
    pivot_highs_count: int = 0
    pivot_lows_count: int = 0
    error_message: str = ""

class RSIDivergenceDetector:
    def __init__(self, rsi_period: int = 14, pivot_bars: int = 5,
                 lookback_candles: int = 1440):
        ...

    def evaluate(self, candles: List[Candle],
                 last_signal_pivots: Optional[Tuple[int, int, int, int]] = None
                 ) -> DetectorResult:
        """Main entry point. Returns DetectorResult with signal if divergence found."""
        ...

    def compute_rsi(self, closes: np.ndarray) -> np.ndarray:
        """Wilder-smoothed RSI. Returns array of RSI values (NaN for warmup period)."""
        ...

    def find_pivot_highs(self, values: np.ndarray) -> List[int]:
        """Returns indices of pivot highs using pivot_bars left/right comparison."""
        ...

    def find_pivot_lows(self, values: np.ndarray) -> List[int]:
        """Returns indices of pivot lows using pivot_bars left/right comparison."""
        ...
```

**Key Design Decisions:**
- RSI uses Wilder smoothing (alpha = 1/period), not standard EMA. Requires 2×period warmup candles.
- Pivot detection uses `>=` for highs and `<=` for lows (inclusive comparison).
- Price pivots use candle high/low; RSI pivots use RSI at close.
- Divergence compares the two most recent pivots of each type independently.
- 20-candle minimum separation between pivot pairs prevents noise.
- 50-candle maximum temporal gap between price and RSI pivots ensures relevance.
- Signal deduplication uses a tuple of (price_pivot_1_ts, price_pivot_2_ts, rsi_pivot_1_ts, rsi_pivot_2_ts) — if unchanged from last emission, signal is suppressed.
- If both bullish and bearish conditions are met simultaneously, only the one with the more recent confirming pivot is emitted (at most one signal per evaluation).

**Requirement Mapping:** Req 1, Req 2, Req 3, Req 4, Req 5

---

### Component 2: OHLCV Fetcher Extension

**File:** `src/data/ohlcv.py` (extend existing)

**Changes:**
- Add `Timeframe.M5 = "5m"` to the existing Timeframe enum.
- Add `fetch_binance_5m()` function that fetches 1468+ candles via paginated requests (2 requests of 1000, trimmed).
- Extend `OHLCVClient.get()` to support `Timeframe.M5` routing to Binance as primary, GeckoTerminal as fallback 1, DexScreener as fallback 2.
- Add candle validation: discard candles where open/high/low/close <= 0 or high < low.

**Interface Addition:**

```python
class Timeframe(str, Enum):
    M5 = "5m"       # NEW
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"

# In OHLCVClient:
async def get_5m(self, limit: int = 1468) -> List[Candle]:
    """Fetch 5-minute candles with fallback chain: Binance → GeckoTerminal → DexScreener."""
    ...
```

**Requirement Mapping:** Req 6

---

### Component 3: Divergence Bot Runner

**File:** `src/rsi_divergence/runner.py`

**Responsibility:** Orchestrates the trading loop — fetches data, evaluates signals, executes swaps, persists state, sends notifications.

**Interface:**

```python
@dataclass
class RunnerOptions:
    mode: TradingMode
    state_file: Path
    trade_csv: Path
    paper_csv: Path
    settings: RsiDivSettings

async def tick(opts: RunnerOptions) -> TickResult:
    """Single evaluation cycle. Returns result with action taken."""
    ...

async def run_loop(opts: RunnerOptions) -> None:
    """Continuous loop aligned to 5-minute UTC boundaries."""
    ...
```

**Trading Loop Logic (per tick):**

1. Check if cooldown is active (30 min since last swap) → skip if active.
2. Check if a pending transaction exists → skip if pending.
3. Fetch 1468 5m candles via `OHLCVClient.get_5m()`.
4. Call `RSIDivergenceDetector.evaluate()` with candles and last signal pivots from state.
5. If signal is None → log HOLD, persist state, return.
6. If bullish signal:
   - Check USDC balance > 1 → execute full USDC→ETH swap.
   - Else → log "already positioned in ETH".
7. If bearish signal:
   - Check ETH balance > gas_reserve + 0.0001 → execute full ETH→USDC swap.
   - Else → log "already positioned in USDC".
8. On swap success: update state, log trade, send Telegram notification.
9. On swap failure: log error, preserve state, retry next cycle.

**Candle Alignment:**
- Sleep until next UTC 5-minute boundary + 5 seconds (e.g., 10:05:05, 10:10:05, ...).
- Use `datetime.now(timezone.utc)` to compute next boundary.

**Requirement Mapping:** Req 7, Req 8, Req 9, Req 11

---

### Component 4: Swap Execution

**Reuses:** `src/execution/uniswap_v3.py` → `UniswapV3Executor`

**New wrapper:** `src/rsi_divergence/executor.py`

```python
class DivergenceSwapExecutor:
    """Wraps UniswapV3Executor with divergence-specific logic:
    - Full balance swaps (100% minus gas reserve)
    - Gas cost check (skip if > 0.0005 ETH)
    - QuoterV2 with slot0() fallback
    - Token approval verification
    """

    def __init__(self, uniswap: UniswapV3Executor, settings: RsiDivSettings):
        ...

    async def swap_all_usdc_to_eth(self, usdc_balance: float, spot_price: float) -> SwapResult:
        ...

    async def swap_all_eth_to_usdc(self, eth_balance: float, gas_reserve: float, spot_price: float) -> SwapResult:
        ...

@dataclass
class SwapResult:
    success: bool
    tx_hash: str = ""
    amount_in: float = 0.0
    amount_out: float = 0.0
    price: float = 0.0
    gas_cost_eth: float = 0.0
    error: str = ""
```

**Paper Mode:**
- Uses `PaperBroker` with 0.3% fee + 0.5% slippage (combined effective slippage = 80 bps).
- No on-chain transactions.

**Requirement Mapping:** Req 8, Req 9

---

### Component 5: State Store

**File:** `src/rsi_divergence/state_store.py`

**State Schema (JSON, version 1):**

```json
{
  "version": 1,
  "position": "eth",
  "last_signal_ts": 1700000000,
  "last_signal_pivots": [1699990000, 1699995000, 1699991000, 1699996000],
  "last_trade_action": "buy",
  "last_trade_price": 2450.50,
  "last_trade_amount": 2.5,
  "last_swap_ts": 1700000000,
  "updated_at": "2026-01-15T10:05:05Z"
}
```

**Fields:**
- `position`: "eth" | "usdc" — current holding.
- `last_signal_ts`: UTC epoch of last emitted signal (for candle skip on restart).
- `last_signal_pivots`: 4-tuple of pivot timestamps used for deduplication.
- `last_trade_action`: "buy" | "sell" | null.
- `last_trade_price`: execution price of last trade.
- `last_trade_amount`: amount swapped in last trade.
- `last_swap_ts`: UTC epoch of last swap execution (for 30-min cooldown).
- `updated_at`: ISO timestamp of last state write.

**Atomic Write:** Write to temp file in same directory, then `os.replace()`.

**Recovery Logic:**
- Missing/corrupt file → fresh state, infer position from wallet balances.
- Gap > 10 minutes → log warning, resume normally.

**Requirement Mapping:** Req 10

---

### Component 6: Configuration

**File:** `src/rsi_divergence/config.py`

```python
class RsiDivSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RSI_DIV_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Strategy parameters
    rsi_period: int = Field(default=14, ge=2, le=100)
    lookback_days: int = Field(default=5, ge=1, le=30)
    pivot_bars: int = Field(default=5, ge=1, le=50)
    slippage_bps: int = Field(default=50, ge=1, le=500)
    gas_limit_eth: float = Field(default=0.0005, ge=0.0001, le=0.01)
    min_eth_for_gas: float = Field(default=0.005, ge=0.001, le=0.1)
    cooldown_minutes: int = Field(default=30, ge=5, le=1440)
    pivot_min_separation: int = Field(default=20, ge=5, le=200)
    pivot_max_temporal_gap: int = Field(default=50, ge=10, le=500)

    # Mode
    trading_mode: TradingMode = TradingMode.PAPER

    # Paper mode
    paper_initial_eth: float = Field(default=0.0, ge=0.0)
    paper_initial_usdc: float = Field(default=10000.0, ge=0.0)

    # State file
    state_file: Path = Path("logs/rsi_divergence_state.json")

    # Shared (no prefix — read from root .env)
    rpc_http_url: str = "https://mainnet.base.org"
    private_key: str = ""
    pool_address: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @model_validator(mode="after")
    def _validate_live_mode(self) -> "RsiDivSettings":
        if self.trading_mode == TradingMode.LIVE:
            if not self.private_key:
                raise ValueError("PRIVATE_KEY is required for live mode")
            if not self.rpc_http_url or self.rpc_http_url == "https://mainnet.base.org":
                pass  # public RPC is acceptable
        return self

    @property
    def lookback_candles(self) -> int:
        return self.lookback_days * 288  # 288 five-minute candles per day
```

**Requirement Mapping:** Req 15

---

### Component 7: CLI Integration

**File:** `src/rsi_divergence_cli.py`

**Commands:**

| Command | Description |
|---------|-------------|
| `python -m src.rsi_divergence_cli paper run` | Continuous paper trading loop |
| `python -m src.rsi_divergence_cli live run [--yes]` | Continuous live trading loop |
| `python -m src.rsi_divergence_cli paper tick` | Single evaluation cycle |
| `python -m src.rsi_divergence_cli status` | Display current state |
| `python -m src.rsi_divergence_cli backtest [options]` | Run backtest |

**Implementation:** Uses `argparse` with subparsers (consistent with existing `accumulator_swing_cli.py` pattern).

**SIGINT Handling:** Register signal handler that sets a flag; loop checks flag after each tick and persists state before exit.

**Requirement Mapping:** Req 13

---

### Component 8: Backtest Module

**File:** `src/rsi_divergence/backtest.py`

**Interface:**

```python
@dataclass
class BacktestConfig:
    lookback_candles: int = 1440
    rsi_period: int = 14
    pivot_bars: int = 5
    fee_pct: float = 0.003       # 0.3%
    slippage_pct: float = 0.005  # 0.5%
    initial_usdc: float = 10000.0
    cooldown_candles: int = 6    # 30 minutes

@dataclass
class BacktestMetrics:
    total_trades: int
    win_rate: float
    total_return_pct: float
    max_drawdown_pct: float
    profit_factor: float
    sharpe_ratio: float

def run_backtest(candles: List[Candle], config: BacktestConfig) -> BacktestMetrics:
    """Simulate divergence strategy on historical data."""
    ...
```

**Data Source:**
- `--data-file path/to/file.csv` → Load from CSV (columns: timestamp, open, high, low, close, volume).
- `--start-date YYYY-MM-DD --end-date YYYY-MM-DD` → Fetch via OHLCV_Fetcher.

**Metrics Calculation:**
- Win rate: trades where exit_price > entry_price (for buys) or exit_price < entry_price (for sells).
- Max drawdown: peak-to-trough in equity curve (USDC-denominated).
- Profit factor: sum(winning_pnl) / abs(sum(losing_pnl)).
- Sharpe ratio: mean(daily_returns) / std(daily_returns) × sqrt(365).

**Requirement Mapping:** Req 14

---

### Component 9: Logging and Trade History

**Files:** Integrated into `runner.py`

**Log Levels:**
- INFO: Per-cycle summary (timestamp, RSI, pivots, signal, action).
- DEBUG: Full indicator snapshot (RSI, all pivots, divergence details).
- WARNING: Cooldown suppression, state recovery, gap detection.
- ERROR: Swap failures, data fetch failures.

**Trade History CSV:** `logs/rsi_divergence_trades.csv`

Columns: `timestamp,mode,action,reason,price,eth_amount,usdc_amount,fee_usd,eth_balance,usdc_balance`

**Paper Trade CSV:** `logs/rsi_divergence_paper.csv`

Columns: `timestamp,signal_type,direction,amount_in,amount_out,price,fee,eth_balance,usdc_balance`

**Requirement Mapping:** Req 12

---

### Component 10: Telegram Notifications

**Reuses:** Existing Telegram utility in `src/infra/` (if available) or standalone async HTTP POST to Telegram Bot API.

**Events Notified:**
- Trade executed (paper or live): signal type, direction, amount, price, balances.
- Bot start/stop: mode, timestamp.
- Persistent error (3+ consecutive failures): error description (max 500 chars), throttled to 1 per 15 minutes.

**Graceful Degradation:** If credentials missing → log warning at startup, operate without notifications.

**Requirement Mapping:** Req 11

---

## File Structure

```
src/
├── rsi_divergence/
│   ├── __init__.py
│   ├── config.py          # RsiDivSettings (pydantic-settings)
│   ├── detector.py        # RSIDivergenceDetector (pure computation)
│   ├── executor.py        # DivergenceSwapExecutor (wraps UniswapV3Executor)
│   ├── runner.py          # tick() and run_loop() orchestration
│   ├── state_store.py     # JSON state persistence
│   └── backtest.py        # Backtest simulation engine
├── rsi_divergence_cli.py  # CLI entry point (__main__)
└── data/
    └── ohlcv.py           # Extended with Timeframe.M5 support
```

## Data Flow

```
Every 5 minutes (UTC-aligned):
  1. runner.tick()
  2. → OHLCVClient.get_5m(limit=1468)
  3. → RSIDivergenceDetector.evaluate(candles, last_pivots)
  4. → If signal AND not cooldown AND not already_positioned:
  5.   → DivergenceSwapExecutor.swap_all_*()  (or PaperBroker in paper mode)
  6.   → state_store.save_state()
  7.   → telegram.send_notification()
  8.   → trade_history.append_row()
  9. → Log cycle result
```

## Error Handling Strategy

| Error Type | Handling |
|-----------|----------|
| OHLCV fetch failure (all sources) | Log, Telegram alert, skip cycle, retry next tick |
| Swap revert | Retry 3× with exponential backoff (5s, 15s, 45s), then log + Telegram |
| Gas too high (> 0.0005 ETH) | Skip swap, log warning, retry on next signal |
| State file corrupt | Fresh state, infer position from wallet, log warning |
| Invalid config | Exit with non-zero code and error message |
| Telegram send failure | Log warning, continue operation |

## Configuration Keys

| Environment Variable | Default | Range | Description |
|---------------------|---------|-------|-------------|
| `RSI_DIV_RSI_PERIOD` | 14 | 2–100 | RSI calculation period |
| `RSI_DIV_LOOKBACK_DAYS` | 5 | 1–30 | Lookback window in days |
| `RSI_DIV_PIVOT_BARS` | 5 | 1–50 | Bars for pivot detection |
| `RSI_DIV_SLIPPAGE_BPS` | 50 | 1–500 | Max slippage in basis points |
| `RSI_DIV_GAS_LIMIT_ETH` | 0.0005 | 0.0001–0.01 | Max gas cost to proceed |
| `RSI_DIV_MIN_ETH_FOR_GAS` | 0.005 | 0.001–0.1 | ETH reserve for gas |
| `RSI_DIV_COOLDOWN_MINUTES` | 30 | 5–1440 | Min time between swaps |
| `RSI_DIV_STATE_FILE` | logs/rsi_divergence_state.json | — | State file path |
| `RSI_DIV_TRADING_MODE` | paper | paper/live | Trading mode |
| `RSI_DIV_PAPER_INITIAL_ETH` | 0.0 | ≥0 | Paper mode starting ETH |
| `RSI_DIV_PAPER_INITIAL_USDC` | 10000.0 | ≥0 | Paper mode starting USDC |
| `TRADING_MODE` | paper | paper/live | Global trading mode (shared) |
| `RPC_HTTP_URL` | https://mainnet.base.org | — | Base RPC endpoint |
| `PRIVATE_KEY` | — | — | Wallet private key (live only) |
| `TELEGRAM_BOT_TOKEN` | — | — | Telegram bot token |
| `TELEGRAM_CHAT_ID` | — | — | Telegram chat ID |

## Testing Strategy

- **Unit tests** (`tests/test_rsi_divergence/`):
  - `test_detector.py`: RSI calculation, pivot detection, divergence logic.
  - `test_state_store.py`: Atomic write, load/save, corruption recovery.
  - `test_config.py`: Validation, defaults, range enforcement.
- **Property-based tests** (Hypothesis):
  - Determinism: same input → same output.
  - Mutual exclusion: never both bullish and bearish.
  - Self-consistency: signal metadata matches divergence conditions.
- **Integration tests**:
  - `test_runner.py`: Mock OHLCV + mock executor, verify full tick cycle.
  - `test_backtest.py`: Known dataset with expected trades.
