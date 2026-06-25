# Technical Design: Multi-Asset Bottom Detector

## Overview

The Multi-Asset Bottom Detector extends the existing single-asset ETH detector to evaluate 12 cryptocurrency assets in parallel. It reuses all existing pure-function analyzers and the confluence scorer unchanged. New code is isolated in a `MultiAssetDetector` orchestrator (`src/bottom_detector/multi.py`) and a `BinanceCandleFetcher` (`src/bottom_detector/fetchers/binance_candles.py`). The existing `FundingRateFetcher` is parameterized to accept any symbol. State and notifications are handled per-asset with independent file paths and deduplication flags.

### Design Principles

1. **Minimal changes to existing code**: The single-asset ETH path remains untouched. Only the `FundingRateFetcher` gains a `symbol` constructor parameter (defaulting to `"ETHUSDT"` for backward compatibility), and `state_store.load_state`/`save_state` already accept a `path` parameter.
2. **Reuse over duplication**: All analyzers (`analyze_volume`, `analyze_mtf_rsi`, `analyze_funding_rate`, `compute_confluence`) are called directly — no forking.
3. **Error isolation**: Each asset is evaluated independently via `asyncio.gather(return_exceptions=True)`. A failure in one asset never propagates to others.
4. **Single session**: One `aiohttp.ClientSession` is created per evaluation cycle and shared across all concurrent fetches.
5. **Testability**: The orchestrator's core logic (asset list parsing, path construction, result aggregation) is pure and property-testable.

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| New file `multi.py` for orchestrator | Keeps existing `detector.py` unchanged; clear separation |
| New file `fetchers/binance_candles.py` | Existing candle fetching uses pool-address-based OHLCV client; multi-asset needs direct Binance klines by symbol |
| Parameterize `FundingRateFetcher(symbol=...)` | Minimal change — add constructor param with default `"ETHUSDT"` |
| `asyncio.gather(return_exceptions=True)` | Collects all results/exceptions without cancelling siblings |
| Per-asset state files `logs/bottom_detector_state_{symbol_lower}.json` | Avoids conflicts with existing `logs/bottom_detector_state.json` |
| Per-asset dedup dict in notifier | Simple `dict[str, bool]` keyed by symbol |

## Architecture

```
src/
├── bottom_detector/
│   ├── multi.py                          # NEW — MultiAssetDetector orchestrator
│   ├── fetchers/
│   │   ├── binance_candles.py            # NEW — BinanceCandleFetcher
│   │   ├── funding_rate.py              # MODIFIED — add symbol param
│   │   └── exchange_flow.py             # UNCHANGED
│   ├── detector.py                       # UNCHANGED
│   ├── state_store.py                    # UNCHANGED (already accepts path param)
│   ├── notifier.py                       # UNCHANGED (new MultiAssetNotifier wraps it)
│   ├── config.py                         # UNCHANGED
│   ├── models.py                         # UNCHANGED
│   ├── scorer.py                         # UNCHANGED
│   └── analyzers/                        # UNCHANGED
├── bottom_detector_cli.py                # MODIFIED — add --multi flag
```

```mermaid
graph TD
    subgraph "CLI Layer"
        CLI[bottom_detector_cli.py]
    end

    subgraph "Multi-Asset Orchestrator"
        MAD[MultiAssetDetector]
        ALP[AssetListParser]
    end

    subgraph "Per-Asset Pipeline"
        BCF[BinanceCandleFetcher]
        FRF[FundingRateFetcher - parameterized]
        EFF[ExchangeFlowFetcher - ETH only]
        BD[BottomDetector - existing]
    end

    subgraph "Shared Infrastructure"
        SS[state_store - per-asset paths]
        MAN[MultiAssetNotifier]
        CFG[BottomDetectorSettings - shared]
    end

    CLI -->|--multi| MAD
    MAD --> ALP
    MAD -->|asyncio.gather| BCF
    MAD -->|asyncio.gather| FRF
    MAD -->|ETH only| EFF
    MAD --> BD
    MAD --> SS
    MAD --> MAN
    MAD --> CFG
```

## Components and Interfaces


### Asset List Parser (Pure Function)

```python
# src/bottom_detector/multi.py

DEFAULT_ASSETS: list[str] = [
    "ETH", "BTC", "SOL", "XRP", "DOGE", "XLM",
    "AVAX", "NEAR", "SUI", "HYPE", "LTC", "TRX",
]


def parse_asset_list(raw: str | None) -> list[str]:
    """Parse and validate the BOTTOM_MULTI_ASSETS environment variable.

    Parameters
    ----------
    raw : str | None
        Raw env var value (comma-separated symbols), or None if unset.

    Returns
    -------
    list[str]
        List of uppercase, stripped, validated ticker symbols.

    Raises
    ------
    SystemExit
        If any symbol contains non-alphanumeric characters after stripping.
    """
```

**Logic:**
1. If `raw` is None or empty after strip → return `DEFAULT_ASSETS`
2. Split by comma, strip whitespace from each token
3. Convert each to uppercase
4. Filter out empty strings
5. For each symbol: if not `symbol.isalnum()` → `sys.exit(1)` with error message identifying the invalid symbol
6. Return validated list

### BinanceCandleFetcher

```python
# src/bottom_detector/fetchers/binance_candles.py

BINANCE_SPOT_BASE = "https://api.binance.com"
KLINES_ENDPOINT = "/api/v3/klines"
DEFAULT_LIMIT = 200
FETCH_TIMEOUT_SECONDS = 15


class BinanceCandleFetcher:
    """Fetches 4H OHLCV klines from Binance public API for any {SYMBOL}USDT pair.

    Parameters
    ----------
    symbol : str
        Base asset ticker (e.g., "ETH", "BTC"). Appends "USDT" automatically.
    limit : int
        Number of candles to request (default 200).
    """

    def __init__(self, symbol: str, limit: int = DEFAULT_LIMIT) -> None:
        self._pair = f"{symbol.upper()}USDT"
        self._limit = limit

    @property
    def pair(self) -> str:
        """The constructed trading pair (e.g., 'ETHUSDT')."""
        return self._pair

    async def fetch(self, session: aiohttp.ClientSession) -> list[dict] | None:
        """Fetch 4H candles from Binance.

        Returns
        -------
        list[dict] | None
            List of candle dicts with keys: timestamp, open, high, low, close, volume.
            Returns None if the API returns non-200 or parsing fails.
        """
```

**Logic:**
1. Construct URL: `{BINANCE_SPOT_BASE}/api/v3/klines?symbol={pair}&interval=4h&limit={limit}`
2. GET with 15s timeout
3. If status != 200 → log warning, return None
4. Parse response (list of lists) into candle dicts:
   - `timestamp`: `int(item[0]) // 1000` (Binance returns ms)
   - `open`: `float(item[1])`
   - `high`: `float(item[2])`
   - `low`: `float(item[3])`
   - `close`: `float(item[4])`
   - `volume`: `float(item[5])`
5. Return list of dicts

### FundingRateFetcher (Modified)

```python
# src/bottom_detector/fetchers/funding_rate.py — MODIFIED

class FundingRateFetcher:
    """Fetches perpetual funding rates with Binance primary / Bybit fallback.

    Parameters
    ----------
    symbol : str
        Trading pair symbol (e.g., "ETHUSDT", "BTCUSDT").
        Defaults to "ETHUSDT" for backward compatibility.
    cache_ttl_seconds : float
        Cache TTL in seconds (default 8 hours).
    """

    def __init__(
        self,
        symbol: str = "ETHUSDT",
        cache_ttl_seconds: float = CACHE_TTL_SECONDS,
    ) -> None:
        self._symbol = symbol.upper()
        self._cache: _CacheEntry | None = None
        self._cache_ttl = cache_ttl_seconds
```

**Changes:**
- Add `symbol` parameter to `__init__` (default `"ETHUSDT"` preserves backward compat)
- Replace hardcoded `BINANCE_SYMBOL` / `BYBIT_SYMBOL` constants with `self._symbol` in URL construction
- Each `FundingRateFetcher` instance has its own `_cache` → separate cache per symbol automatically

### MultiAssetDetector (Orchestrator)

```python
# src/bottom_detector/multi.py

@dataclass
class AssetResult:
    """Result of evaluating a single asset."""
    symbol: str
    confluence_result: ConfluenceResult | None
    error: str | None = None


class MultiAssetDetector:
    """Orchestrates parallel evaluation of multiple assets.

    Parameters
    ----------
    config : BottomDetectorSettings
        Shared configuration for all assets.
    assets : list[str]
        List of asset ticker symbols to evaluate.
    """

    def __init__(
        self,
        config: BottomDetectorSettings,
        assets: list[str],
    ) -> None:
        self._config = config
        self._assets = assets
        self._funding_fetchers: dict[str, FundingRateFetcher] = {
            symbol: FundingRateFetcher(symbol=f"{symbol}USDT")
            for symbol in assets
        }
        self._flow_fetcher = ExchangeFlowFetcher(api_url=config.flow_api)
        self._states: dict[str, DetectorState] = {}
        self._load_states()

    def _load_states(self) -> None:
        """Load persisted state for each asset."""
        for symbol in self._assets:
            path = state_path_for_symbol(symbol)
            self._states[symbol] = load_state(path) or DetectorState()

    async def evaluate_all(
        self, session: aiohttp.ClientSession
    ) -> list[AssetResult]:
        """Evaluate all assets concurrently.

        Uses asyncio.gather(return_exceptions=True) so one failure
        does not cancel other evaluations.

        Returns
        -------
        list[AssetResult]
            Results for each asset (success or error).
        """

    async def _evaluate_single(
        self,
        symbol: str,
        session: aiohttp.ClientSession,
        exchange_flows: list[FlowEntry] | None,
        eval_timestamp: int,
    ) -> AssetResult:
        """Evaluate a single asset."""

    def persist_states(self) -> None:
        """Persist state for each asset independently."""
        for symbol in self._assets:
            path = state_path_for_symbol(symbol)
            try:
                save_state(self._states[symbol], path)
            except Exception as e:
                logger.warning("Failed to persist state for %s: %s", symbol, e)
```

**`evaluate_all` Logic:**
1. `eval_timestamp = int(time.time())`
2. If "ETH" in assets → fetch exchange flows once (shared across ETH evaluation)
3. Create coroutines: one `_evaluate_single(symbol, session, flows_or_none, eval_timestamp)` per asset
4. `results = await asyncio.gather(*coros, return_exceptions=True)`
5. Convert exceptions to `AssetResult(symbol=..., confluence_result=None, error=str(exc))`
6. Log summary: `"Multi-asset evaluation: {success_count}/{total} succeeded, {fail_count} failed"`
7. Return list of `AssetResult`

**`_evaluate_single` Logic:**
1. Fetch candles via `BinanceCandleFetcher(symbol).fetch(session)`
2. If candles is None → return `AssetResult(symbol, None, "candle_fetch_failed")`
3. Fetch funding rates via `self._funding_fetchers[symbol].fetch(session)`
4. Determine exchange_flows: pass the provided value (non-None only for ETH)
5. Create `BottomDetector(self._config, self._states[symbol])`
6. Call `detector.evaluate(candles, funding_rates, exchange_flows, eval_timestamp)`
7. Return `AssetResult(symbol, result, None)`

### MultiAssetNotifier

```python
# src/bottom_detector/multi.py

class MultiAssetNotifier:
    """Per-asset Telegram notification with deduplication.

    Wraps the notification logic to support multiple assets, each with
    independent deduplication state.

    Parameters
    ----------
    bot_token : str | None
        Telegram bot token.
    chat_id : str | None
        Telegram chat ID.
    """

    def __init__(self, bot_token: str | None, chat_id: str | None) -> None:
        self._token = (bot_token or "").strip()
        self._chat_id = (chat_id or "").strip()
        self._enabled = bool(self._token and self._chat_id)
        self._notified: dict[str, bool] = {}  # symbol → has been notified

    @classmethod
    def from_env(cls) -> "MultiAssetNotifier":
        """Create from environment variables."""
        return cls(
            bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        )

    async def handle_result(
        self,
        symbol: str,
        result: ConfluenceResult,
        is_buy_active: bool,
        session: aiohttp.ClientSession,
    ) -> bool:
        """Handle notification for a single asset result.

        Sends notification on threshold crossing (dedup per asset).
        Resets dedup when score drops below exit threshold.

        Returns True if a notification was sent.
        """

    def reset(self, symbol: str) -> None:
        """Reset deduplication flag for an asset (score dropped below exit)."""
        self._notified[symbol] = False

    def _format_message(self, symbol: str, result: ConfluenceResult) -> str:
        """Format notification message with asset symbol."""
```

**`_format_message` output:**
```
🟢 BOTTOM DETECTOR — BUY Signal

Asset: {SYMBOL}
Confluence Score: {score:.3f}

Contributing Signals:
  • volume: {strength:.3f}
  • mtf_rsi: {strength:.3f}
  • funding_rate: {strength:.3f}

Action: BUY
```

### State Path Helper (Pure Function)

```python
# src/bottom_detector/multi.py

def state_path_for_symbol(symbol: str) -> Path:
    """Compute the state file path for a given asset symbol.

    Parameters
    ----------
    symbol : str
        Asset ticker (e.g., "BTC", "SOL").

    Returns
    -------
    Path
        Path object: logs/bottom_detector_state_{symbol_lower}.json
    """
    return Path(f"logs/bottom_detector_state_{symbol.lower()}.json")
```

### CLI Modifications

```python
# src/bottom_detector_cli.py — MODIFIED

def parse_args() -> argparse.Namespace:
    # ... existing code ...

    # Add --multi flag to run, tick, status subcommands
    s_run = sub.add_parser("run", help="Continuous evaluation loop")
    s_run.add_argument("--multi", action="store_true", help="Multi-asset mode")

    s_tick = sub.add_parser("tick", help="Single evaluation cycle")
    s_tick.add_argument("--multi", action="store_true", help="Multi-asset mode")

    s_status = sub.add_parser("status", help="Print detector status")
    s_status.add_argument("--multi", action="store_true", help="Show all assets")
    # ... rest unchanged ...
```

**Routing logic in `main()`:**
```python
if args.cmd == "run":
    if getattr(args, "multi", False):
        exit_code = asyncio.run(_cmd_run_multi(args))
    else:
        exit_code = asyncio.run(_cmd_run(args))  # existing
```

## Data Models

### AssetResult

```python
@dataclass
class AssetResult:
    symbol: str
    confluence_result: ConfluenceResult | None
    error: str | None = None

    @property
    def success(self) -> bool:
        return self.confluence_result is not None
```

### Configuration (Environment Variables)

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `BOTTOM_MULTI_ASSETS` | str | `"ETH,BTC,SOL,XRP,DOGE,XLM,AVAX,NEAR,SUI,HYPE,LTC,TRX"` | Comma-separated asset list |
| All existing `BOTTOM_*` vars | — | — | Shared across all assets |

No new pydantic settings class is needed. The asset list is parsed separately via `parse_asset_list(os.environ.get("BOTTOM_MULTI_ASSETS"))`.

## Error Handling

### Per-Asset Error Isolation

| Condition | Behavior |
|-----------|----------|
| Candle fetch fails for one asset | Skip that asset, log warning, continue others |
| Funding rate fetch fails for one asset | Mark funding signal unavailable, score with remaining signals |
| Exchange flow fetch fails (ETH) | Mark flow signal unavailable for ETH, score with remaining signals |
| State persistence fails for one asset | Log warning, continue persisting others |
| Notification send fails for one asset | Log warning, continue with next asset |

### Orchestrator-Level Errors

| Condition | Behavior |
|-----------|----------|
| Invalid asset list (non-alphanumeric symbol) | Exit with code 1 and error message |
| All assets fail evaluation | Log error summary, persist whatever state exists, exit tick with code 1 |
| Session creation fails | Exit with code 1 |

### Summary Logging

After each evaluation cycle, the orchestrator logs:
```
Multi-asset evaluation complete: 10/12 succeeded, 2 failed [DOGE: candle_fetch_failed, HYPE: timeout]
```


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Asset List Parsing and Normalization

*For any* comma-separated string of alphanumeric tokens (possibly with leading/trailing whitespace per token), `parse_asset_list` SHALL return a list where each element equals the corresponding token stripped of whitespace and uppercased, and the list length equals the number of non-empty tokens after splitting.

**Validates: Requirements 1.1, 1.3**

### Property 2: Invalid Symbol Rejection

*For any* comma-separated string where at least one token (after stripping whitespace) contains a non-alphanumeric character, `parse_asset_list` SHALL raise SystemExit (non-zero exit code).

**Validates: Requirements 1.4**

### Property 3: Error Isolation Across Assets

*For any* set of N assets (N >= 2) where exactly one asset's evaluation raises an exception, the `MultiAssetDetector.evaluate_all` method SHALL return N results where at least N-1 have `success == True` (assuming the non-failing assets have valid data).

**Validates: Requirements 2.3, 10.1, 10.3**

### Property 4: Trading Pair Construction

*For any* valid alphanumeric ticker symbol, `BinanceCandleFetcher(symbol).pair` SHALL equal `symbol.upper() + "USDT"`.

**Validates: Requirements 3.2, 4.1**

### Property 5: Per-Symbol Cache Isolation

*For any* two distinct symbols A and B, fetching and caching funding rate data for symbol A SHALL NOT affect the cache state or return value when subsequently fetching for symbol B (each `FundingRateFetcher` instance maintains independent cache).

**Validates: Requirements 4.4**

### Property 6: Non-ETH Exchange Flow Exclusion

*For any* asset symbol that is not "ETH", the `_evaluate_single` method SHALL pass `None` for `exchange_flows` to the detector's `evaluate` method, causing the exchange flow signal to be marked unavailable.

**Validates: Requirements 5.2**

### Property 7: Per-Asset State File Path Construction

*For any* valid asset symbol, `state_path_for_symbol(symbol)` SHALL return a Path equal to `Path(f"logs/bottom_detector_state_{symbol.lower()}.json")`, and this path SHALL differ from the existing single-asset `STATE_FILE_PATH` (`logs/bottom_detector_state.json`).

**Validates: Requirements 6.1, 9.3**

### Property 8: Notification Message Contains Required Fields

*For any* valid asset symbol (alphanumeric, non-empty) and any valid `ConfluenceResult` (score in [0.0, 1.0], at least one available signal with strength > 0), the formatted notification message SHALL contain: the asset symbol, the score formatted to 3 decimal places, at least one signal name with its strength, and the string "BUY".

**Validates: Requirements 7.1, 7.4**

### Property 9: Per-Asset Notification Deduplication

*For any* asset symbol, calling `handle_result` twice consecutively with `is_buy_active=True` SHALL send at most one notification (the second call is suppressed). After calling `reset(symbol)`, the next `handle_result` with `is_buy_active=True` SHALL send a notification again.

**Validates: Requirements 7.2, 7.3**

## Testing Strategy

### Property-Based Tests (Hypothesis)

**Library:** `hypothesis` (already in project dependencies)
**Minimum iterations:** 100 per property (configured via `@settings(max_examples=100)`)
**Tag format:** `# Feature: multi-asset-bottom-detector, Property {N}: {title}`

**Test file:** `tests/test_multi_asset_properties.py`

Properties 1-9 are implemented as Hypothesis tests with `@given` decorator using custom strategies:
- `valid_symbol()`: generates 2-5 character uppercase alphanumeric strings
- `valid_asset_list_str()`: generates comma-separated valid symbols with optional whitespace
- `invalid_asset_list_str()`: generates strings with at least one non-alphanumeric token
- `valid_confluence_result()`: generates ConfluenceResult with score in [0,1] and valid signal data

### Unit Tests (Example-Based)

**Test file:** `tests/test_multi_asset_unit.py`

- Default asset list when env var is unset (Req 1.2)
- Shared config across all assets (Req 1.5)
- Candle limit = 200 (Req 3.3)
- --multi flag accepted on run, tick, status (Req 8.4)
- Single-asset state file unchanged (Req 9.2)
- Summary log format (Req 10.4)

### Integration Tests (Mocked I/O)

**Test file:** `tests/test_multi_asset_integration.py`

- Concurrent evaluation with mocked Binance API (Req 2.1, 2.2)
- Session sharing verification (Req 2.2)
- Binance klines response parsing (Req 3.1)
- Non-200 response handling (Req 3.4)
- Funding rate with parameterized symbol (Req 4.2, 4.3)
- ETH includes exchange flow, others don't (Req 5.1)
- CLI --multi routing (Req 8.1, 8.2, 8.3, 8.5)
- Existing single-asset path unchanged (Req 9.1)
