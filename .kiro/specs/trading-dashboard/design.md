# Design Document: Trading Dashboard

## Overview

Trading Dashboard is a web-based monitoring and control system for ETH/USDC trading bots running on a local machine. The architecture consists of two main components:

1. **Backend** — FastAPI server (Python) that provides REST API and WebSocket endpoints for bot data, real-time prices, trade history, and bot lifecycle control.
2. **Frontend** — React TypeScript SPA that displays a dashboard with modular widgets, candlestick chart, and interactive controls.

Both components run locally (backend on `localhost:8000`, frontend on `localhost:3000`) and communicate via REST + WebSocket. The backend reads state from existing files (CSV logs, JSON state files, `.env`) and controls bots through subprocess management.

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| FastAPI for backend | Async-native, WebSocket support built-in, auto-generated OpenAPI docs |
| React + TypeScript frontend | Type safety, component ecosystem, familiar for trading UI |
| Lightweight Charts (TradingView) | Purpose-built for financial charts, performant, free |
| File-based data (no DB) | Bots already write to CSV/JSON; avoids migration complexity |
| In-memory cache for candles | Low latency, data can be re-fetched from Binance if lost |
| Subprocess management for bot control | Bots already run via .bat files; subprocess preserves existing behavior |

## Architecture

```mermaid
graph TB
    subgraph Frontend ["Frontend (localhost:3000)"]
        App[React App]
        Widgets[Widget Registry]
        Theme[Theme Provider]
        WS_Client[WebSocket Client]
    end

    subgraph Backend ["Backend (localhost:8000)"]
        API[FastAPI Router]
        BotMgr[Bot Manager]
        PriceSvc[Price Service]
        TradeStore[Trade Store]
        AlertStore[Alert Store]
        ConfigMgr[Config Manager]
        SignalSvc[Signal Service]
    end

    subgraph External ["External"]
        Binance[Binance WebSocket/REST]
    end

    subgraph Local ["Local Filesystem"]
        CSV[CSV Trade Logs]
        JSON[Bot State JSON]
        ENV[.env Config]
        BAT[Bot .bat Files]
    end

    App --> WS_Client
    WS_Client -->|WebSocket| API
    App -->|REST| API

    API --> BotMgr
    API --> PriceSvc
    API --> TradeStore
    API --> AlertStore
    API --> ConfigMgr
    API --> SignalSvc

    PriceSvc -->|WebSocket stream| Binance
    PriceSvc -->|REST /api/v3/klines| Binance

    BotMgr --> BAT
    BotMgr --> JSON
    TradeStore --> CSV
    AlertStore --> CSV
    ConfigMgr --> ENV
    SignalSvc --> CSV
    SignalSvc --> JSON
```

### Data Flow

```mermaid
sequenceDiagram
    participant F as Frontend
    participant B as Backend
    participant Bin as Binance
    participant FS as Filesystem

    Note over B,Bin: Startup
    B->>Bin: Fetch historical candles (6 intervals × 1000)
    B->>FS: Read bot state files
    B->>B: Initialize in-memory cache

    Note over F,B: Client Connection
    F->>B: Connect WebSocket /ws/price
    B->>F: Send cached candles (up to 500)
    
    Note over B,Bin: Continuous
    Bin->>B: Stream kline_1m data
    B->>F: Broadcast new candle to all clients
    
    Note over F,B: User Actions
    F->>B: POST /api/bots/{id}/start
    B->>FS: Launch .bat subprocess
    B->>F: 200 {status: running}
    B->>F: WebSocket /ws/bots status update
```

## Components and Interfaces

### Backend Components

#### 1. FastAPI Application (`src/dashboard/backend/main.py`)

Entry point that configures the server, CORS, and mounts all routers.

```python
# Startup configuration
class AppConfig(BaseSettings):
    dashboard_port: int = 8000  # env: DASHBOARD_PORT
    dashboard_cors_origin: str = "http://localhost:3000"  # env: DASHBOARD_CORS_ORIGIN
```

#### 2. Price Service (`src/dashboard/backend/services/price_service.py`)

Manages Binance WebSocket connection and in-memory candle cache.

```python
class PriceService:
    """Manages real-time price data from Binance."""
    
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def get_cached_candles(self, interval: str, limit: int) -> list[Candle]: ...
    async def subscribe(self, ws: WebSocket) -> None: ...
    async def unsubscribe(self, ws: WebSocket) -> None: ...
    
    # Internal
    _cache: dict[str, deque[Candle]]  # interval -> candles, max 1000 per interval
    _ws_cache_1m: deque[Candle]  # 500 most recent 1m candles for WS clients
    _clients: set[WebSocket]  # connected clients, max 50
    _binance_connected: bool
```

#### 3. Bot Manager (`src/dashboard/backend/services/bot_manager.py`)

Monitors bot processes and handles start/stop lifecycle.

```python
BOT_REGISTRY: dict[str, BotConfig] = {
    "accumulator_swing": BotConfig(
        name="Accumulator Swing",
        bat_file="accumulator_run.bat",
        state_file="logs/accumulator_state.json",
        mode="paper",
    ),
    "bottom_detector_multi": BotConfig(
        name="Bottom Detector Multi",
        bat_file="bottom_detector_multi.bat",
        state_file="logs/bottom_detector_state_eth.json",
        mode="live",
    ),
    "bottom_detector_macro": BotConfig(
        name="Bottom Detector Macro",
        bat_file="bottom_detector_macro.bat",
        state_file="logs/macro_bottom_state_eth.json",
        mode="live",
    ),
    "rsi_divergence": BotConfig(
        name="RSI Divergence",
        bat_file="rsi_divergence_run.bat",
        state_file="logs/rsi_divergence_state.json",
        mode="paper",
    ),
    "alerts": BotConfig(
        name="Alerts",
        bat_file="alerts.bat",
        state_file=None,
        mode="live",
    ),
    "monitor_daemon": BotConfig(
        name="Monitor Daemon",
        bat_file="monitor_daemon.bat",
        state_file=None,
        mode="live",
    ),
}

class BotManager:
    async def get_all_statuses(self) -> list[BotStatus]: ...
    async def start_bot(self, bot_id: str) -> BotStatus: ...
    async def stop_bot(self, bot_id: str) -> BotStatus: ...
    async def subscribe_status(self, ws: WebSocket) -> None: ...
```


#### 4. Trade Store (`src/dashboard/backend/services/trade_store.py`)

Reads and aggregates trade data from CSV log files.

```python
class TradeStore:
    """Reads trade history from CSV files in logs/ directory."""
    
    def get_trades(self, limit: int = 50, bot: str | None = None) -> list[Trade]: ...
    def get_pnl(self, days: int = 7) -> PnLResponse: ...
    def get_signals(self, from_ts: int | None = None, to_ts: int | None = None) -> list[Signal]: ...
    
    # File discovery pattern
    TRADE_FILE_PATTERNS = ["*_paper.csv", "*_trades.csv", "trades_history.csv"]
```

#### 5. Alert Store (`src/dashboard/backend/services/alert_store.py`)

Reads alert history from log files.

```python
class AlertStore:
    """Reads alert history from log files."""
    
    def get_alerts(self, limit: int = 50, alert_type: str | None = None) -> list[Alert]: ...
```

#### 6. Config Manager (`src/dashboard/backend/services/config_manager.py`)

Reads/writes bot configuration from the `.env` file with validation.

```python
SENSITIVE_PARAMS = frozenset({"PRIVATE_KEY", "TELEGRAM_BOT_TOKEN"})

class ConfigManager:
    """Manages bot configuration via .env file."""
    
    def get_config(self, bot_id: str) -> list[ParamMeta]: ...
    def update_config(self, bot_id: str, params: dict[str, Any]) -> UpdateResult: ...
    
    # Atomic write: write to .env.tmp, validate, then rename
```

#### 7. Signal Service (`src/dashboard/backend/services/signal_service.py`)

Extracts buy/sell signals and bottom detector data from state files.

```python
class SignalService:
    """Extracts trading signals from bot state and trade files."""
    
    def get_signals(self, from_ts: int | None, to_ts: int | None) -> list[Signal]: ...
    def get_bottom_signals(self) -> list[BottomSignal]: ...
```

### API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check |
| GET | `/api/candles` | Historical candlestick data |
| GET | `/api/bots` | All bot statuses |
| POST | `/api/bots/{bot_id}/start` | Start a bot |
| POST | `/api/bots/{bot_id}/stop` | Stop a bot |
| GET | `/api/bots/{bot_id}/config` | Bot configuration |
| PUT | `/api/bots/{bot_id}/config` | Update bot configuration |
| GET | `/api/pnl` | Profit/Loss data |
| GET | `/api/trades` | Trade history |
| GET | `/api/alerts` | Alert history |
| GET | `/api/signals` | Buy/sell signals |
| GET | `/api/signals/bottom` | Bottom detector signals |
| WS | `/ws/price` | Real-time price stream |
| WS | `/ws/bots` | Bot status updates |

### Frontend Components

#### Widget Registry Pattern

```typescript
interface WidgetRegistration {
  name: string;              // unique identifier (1-64 chars, alphanumeric + underscore)
  component: React.FC<WidgetProps>;
  defaultSize: { columns: number; rows: number };  // grid units
  dataDependencies: string[];  // data stream identifiers
}

interface WidgetProps {
  dataSource: string;
  width: number;
  height: number;
  onError: (error: Error) => void;
}
```

#### Registered Widgets

1. **CandlestickChart** — OHLC chart with indicators (EMA, Bollinger Bands), signal overlays
2. **BotStatusPanel** — Bot list with status indicators and start/stop controls
3. **PnLWidget** — Daily/weekly P/L display with sparkline
4. **TradeTable** — Paginated trade history table
5. **AlertHistoryPanel** — Alert list with type/severity filtering
6. **SignalOverlay** — Integrated into CandlestickChart as overlay layer

#### Layout Configuration (`src/dashboard/frontend/src/config/layout.json`)

```json
{
  "grid": { "columns": 12, "rows": 8 },
  "widgets": [
    { "widget_id": "candlestick_chart", "row": 0, "col": 3, "width": 9, "height": 5, "visible": true },
    { "widget_id": "bot_status_panel", "row": 0, "col": 0, "width": 3, "height": 3, "visible": true },
    { "widget_id": "pnl_widget", "row": 3, "col": 0, "width": 3, "height": 2, "visible": true },
    { "widget_id": "trade_table", "row": 5, "col": 0, "width": 6, "height": 3, "visible": true },
    { "widget_id": "alert_history_panel", "row": 5, "col": 6, "width": 6, "height": 3, "visible": true }
  ]
}
```

### Frontend Architecture

```mermaid
graph TB
    subgraph App
        Router[React Router]
        Sidebar[Sidebar Nav]
        MainPanel[Main Panel]
    end

    subgraph MainPanel
        LayoutEngine[Layout Engine]
        ErrorBoundary[Error Boundaries]
        WidgetGrid[Widget Grid]
    end

    subgraph Services ["Frontend Services"]
        WSManager[WebSocket Manager]
        APIClient[REST API Client]
        ThemeProvider[Theme Provider]
    end

    Router --> Sidebar
    Router --> MainPanel
    LayoutEngine -->|reads| LayoutConfig[layout.json]
    LayoutEngine --> WidgetGrid
    WidgetGrid --> ErrorBoundary
    ErrorBoundary --> Widgets[Individual Widgets]
    Widgets --> WSManager
    Widgets --> APIClient
    ThemeProvider --> App
```


## Data Models

### Backend Models (Pydantic)

```python
from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field


# --- Candle ---
class Candle(BaseModel):
    timestamp: int  # Unix milliseconds
    open: float
    high: float
    low: float
    close: float
    volume: float


class CandleInterval(str, Enum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


# --- Bot ---
class BotStatus(str, Enum):
    RUNNING = "running"
    STOPPED = "stopped"
    UNKNOWN = "unknown"


class BotInfo(BaseModel):
    bot_id: str
    name: str
    status: BotStatus
    uptime_seconds: int = 0
    last_activity: int | None = None  # UTC epoch seconds
    mode: str  # "paper" or "live"
    error_reason: str | None = None


# --- Trade ---
class Trade(BaseModel):
    timestamp: str  # ISO 8601 UTC
    bot_name: str
    action: str  # "buy" or "sell"
    price: float
    amount: float
    total_value: float  # price × amount


# --- P/L ---
class DailyPnL(BaseModel):
    date: str  # YYYY-MM-DD
    pnl_usd: float
    equity_start: float
    equity_end: float


class WeeklyPnL(BaseModel):
    pnl_usd: float
    equity_start: float
    equity_end: float
    start_date: str
    end_date: str


class PnLResponse(BaseModel):
    daily_pnl: list[DailyPnL]
    weekly_pnl: WeeklyPnL
    data_available: bool


# --- Alert ---
class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertType(str, Enum):
    BOTTOM_DETECTED = "bottom_detected"
    MACRO_BOTTOM = "macro_bottom"
    RSI_DIVERGENCE = "rsi_divergence"


class Alert(BaseModel):
    timestamp: str  # ISO 8601 UTC
    type: AlertType
    asset: str
    message: str
    severity: AlertSeverity


# --- Signal ---
class SignalType(str, Enum):
    BUY = "buy"
    SELL = "sell"


class Signal(BaseModel):
    timestamp: str  # ISO 8601 UTC
    type: SignalType
    price: float = Field(gt=0)
    bot_source: str
    reason: str = Field(max_length=200)


# --- Bottom Signal ---
class BottomSignal(BaseModel):
    timestamp: str  # ISO 8601 UTC
    asset: str
    confluence_score: float
    signals_detail: list[dict]  # individual signal strengths
    alert_fired: bool


# --- Config ---
class ParamMeta(BaseModel):
    name: str
    type: str  # "int", "float", "bool", "str"
    value: str | int | float | bool
    default: str | int | float | bool
    min: float | None = None
    max: float | None = None
    description: str = Field(max_length=500)


class ConfigUpdateResult(BaseModel):
    bot_id: str
    updated_params: list[str]
    reload_confirmed: bool
    warning: str | None = None


# --- Health ---
class HealthResponse(BaseModel):
    status: str = "ok"
    timestamp: str  # ISO 8601 UTC


# --- Error ---
class ErrorResponse(BaseModel):
    error: str
    details: dict | None = None


class FileError(BaseModel):
    path: str
    reason: str  # "not_found", "permission_denied", "invalid_json"
```

### Frontend Types (TypeScript)

```typescript
// Candle data
interface Candle {
  timestamp: number;  // Unix ms
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

// Bot status
interface BotInfo {
  bot_id: string;
  name: string;
  status: 'running' | 'stopped' | 'unknown';
  uptime_seconds: number;
  last_activity: number | null;
  mode: 'paper' | 'live';
  error_reason?: string;
}

// WebSocket messages
type WSMessage =
  | { type: 'candle'; data: Candle }
  | { type: 'candles_init'; data: Candle[] }
  | { type: 'status'; connected: boolean }
  | { type: 'bot_update'; data: BotInfo };

// Layout config
interface LayoutConfig {
  grid: { columns: number; rows: number };
  widgets: WidgetPlacement[];
}

interface WidgetPlacement {
  widget_id: string;
  row: number;
  col: number;
  width: number;
  height: number;
  visible: boolean;
}
```

### CSV File Formats (Existing)

**accumulator_paper.csv** (Trade log):
```
ts_utc,mode,reason,price,usd_in,eth_out,fee_usd,eth_balance,usdc_balance
```

**CsvTradeLogger output** (Generic trade log):
```
ts_utc,action,position_id,side,price,size_eth,pnl_usd,reason,extra
```

**Bottom detector state** (`logs/bottom_detector_state_*.json`):
```json
{
  "version": 1,
  "last_eval_timestamp": 1779782400,
  "confluence_score": 0.0,
  "signal_active": { "volume": false, "mtf_rsi": false, ... },
  "is_buy_active": false,
  "updated_at": "2026-05-26T08:00:01+00:00"
}
```


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Port configuration validation

*For any* integer value in the range 1024–65535 provided as `DASHBOARD_PORT`, the backend SHALL configure the server to use that port. *For any* value that is non-integer or outside the range 1024–65535, the backend SHALL reject it and fail to start.

**Validates: Requirements 1.2, 1.6**

### Property 2: Candle cache size invariant

*For any* sequence of N candles received from Binance, the in-memory WebSocket cache SHALL contain exactly min(N, 500) candles, and those candles SHALL be the most recent N candles in chronological order.

**Validates: Requirements 2.6**

### Property 3: WebSocket broadcast completeness

*For any* new candle data received from Binance and any set of connected WebSocket clients (up to 50), every connected client SHALL receive the candle data within 500ms.

**Validates: Requirements 2.4**

### Property 4: Exponential backoff calculation

*For any* sequence of K consecutive reconnection failures, the delay before attempt K SHALL equal min(base_delay × 2^(K-1), max_delay) plus jitter, where base_delay=1s and max_delay is 60s (backend/Binance) or 30s (frontend).

**Validates: Requirements 2.5, 20.3**

### Property 5: Candle interval and limit validation

*For any* `interval` parameter value not in {1m, 5m, 15m, 1h, 4h, 1d}, the `/api/candles` endpoint SHALL return HTTP 422. *For any* `limit` value less than 1, greater than 1000, or non-numeric, the endpoint SHALL return HTTP 422. *For any* valid limit L and available data of size D, the response SHALL contain exactly min(L, D) candles sorted by timestamp ascending.

**Validates: Requirements 3.2, 3.3, 3.4, 3.5**

### Property 6: Bot ID validation and conflict detection

*For any* string not present in the bot registry, endpoints accepting `bot_id` SHALL return HTTP 404. *For any* bot currently in status S, requesting the same status (start when running, stop when stopped) SHALL return HTTP 409.

**Validates: Requirements 5.5, 5.7, 9.6**

### Property 7: Bot start command mapping

*For any* valid `bot_id` in the registry, the start command SHALL resolve to the correct `.bat` file path as defined in the bot configuration mapping.

**Validates: Requirements 5.3**

### Property 8: Equity calculation formula

*For any* non-negative `eth_balance`, positive `price`, and non-negative `usdc_balance`, the equity SHALL equal `(eth_balance × price) + usdc_balance`.

**Validates: Requirements 6.3**

### Property 9: Daily P/L calculation

*For any* sequence of trade records within a single UTC day, the daily P/L SHALL equal the equity at the last record minus the equity at the first record of that day, where equity is computed per Property 8.

**Validates: Requirements 6.4, 6.5**

### Property 10: P/L days parameter validation

*For any* `days` parameter value that is a valid integer between 1 and 90 (inclusive), the `/api/pnl` endpoint SHALL return at most that many daily entries. *For any* value less than 1, greater than 90, or non-integer, the endpoint SHALL return HTTP 422.

**Validates: Requirements 6.6, 6.7**

### Property 11: Trade file discovery pattern

*For any* set of files in the `logs/` directory, the Trade Store SHALL read only files matching the patterns `*_paper.csv`, `*_trades.csv`, or `trades_history.csv`, and SHALL ignore all other files.

**Validates: Requirements 7.2**

### Property 12: Trade record transformation

*For any* valid CSV trade row, the API response SHALL include all required fields (timestamp, bot_name, action, price, amount) and `total_value` SHALL equal `price × amount`.

**Validates: Requirements 7.3**

### Property 13: Trade and alert ordering

*For any* set of trade records returned by `/api/trades`, timestamps SHALL be in strictly non-increasing (descending) order. The same invariant SHALL hold for `/api/alerts` and `/api/signals`.

**Validates: Requirements 7.7, 8.6, 10.1**

### Property 14: Limit parameter behavior

*For any* endpoint accepting a `limit` parameter with valid value L, the response array SHALL contain at most L items. For `/api/trades` valid range is 1–500 (default 50), for `/api/alerts` valid range is 1–200 (default 50), for `/api/signals` maximum is 500.

**Validates: Requirements 7.4, 7.5, 8.4**

### Property 15: Filter parameter correctness

*For any* `bot` filter on `/api/trades`, all returned trades SHALL have `bot_name` matching the filter value. *For any* `type` filter on `/api/alerts`, all returned alerts SHALL have `type` matching the filter value. *For any* valid `from`/`to` range on `/api/signals`, all returned signals SHALL have timestamps within [from, to] inclusive.

**Validates: Requirements 7.6, 8.5, 10.4**

### Property 16: Signal time range validation

*For any* `from` or `to` parameter that is negative, non-numeric, or where `from > to`, the `/api/signals` endpoint SHALL return an error response.

**Validates: Requirements 10.7**

### Property 17: Configuration atomicity

*For any* PUT request to `/api/bots/{bot_id}/config` containing multiple parameters, either ALL parameters SHALL be saved successfully or NONE shall be modified. If any single parameter fails validation, the entire request SHALL be rejected and the `.env` file SHALL remain unchanged.

**Validates: Requirements 9.2, 9.3**

### Property 18: Sensitive parameter exclusion

*For any* GET request to `/api/bots/{bot_id}/config`, the response SHALL never contain parameters named `PRIVATE_KEY` or `TELEGRAM_BOT_TOKEN`. *For any* PUT request attempting to modify these parameters, the endpoint SHALL return HTTP 403.

**Validates: Requirements 9.8**

### Property 19: Partial data resilience

*For any* combination of available and unavailable log files, the backend SHALL return HTTP 200 with data from all successfully-read files, plus an `errors` array listing each failed file path and failure reason.

**Validates: Requirements 20.2**

### Property 20: Widget error isolation

*For any* widget that throws a runtime error during rendering, the error boundary SHALL catch the error and display a fallback UI, while all other widgets SHALL continue to render and function normally.

**Validates: Requirements 13.5, 20.1**


## Error Handling

### Backend Error Strategy

| Scenario | Response | Behavior |
|----------|----------|----------|
| Bot state file not found | 503 + `{error, file, reason: "not_found"}` | Log warning, continue serving other endpoints |
| Bot state file invalid JSON | 503 + `{error, file, reason: "invalid_json"}` | Log warning, return error for that specific file |
| Binance WS disconnected | Continue serving cached data | Reconnect with exponential backoff (1s–60s) |
| Binance REST unavailable (cache exists) | 200 + `X-Data-Stale: true` header | Serve stale cache |
| Binance REST unavailable (no cache) | 503 + descriptive message | Retry on next request |
| CSV file read error | 200 + partial data + `errors[]` | Skip failed file, include in errors array |
| Invalid request parameter | 422 + validation details | FastAPI/Pydantic automatic validation |
| Bot process check fails | Report status "unknown" + `error_reason` | Never crash; degrade gracefully |
| .env write failure | 500 + rollback | Atomic write pattern (write tmp → rename) |
| Subprocess start failure | 500 + reason | Detect exit within 2s as failure |

### Frontend Error Strategy

| Scenario | UI Behavior |
|----------|-------------|
| Widget data fetch fails | Show error message in widget area; other widgets unaffected |
| WebSocket disconnected | Show "reconnecting" banner; exponential backoff 1s–30s |
| WebSocket disconnected >30s | Show stale-data indicator on affected widgets with last-update timestamp |
| WebSocket reconnected | Clear indicators; reload fresh data for all active widgets |
| Backend unreachable | Show "Backend offline" banner; retry every 5s (max 5 attempts for chart) |
| Layout config invalid | Fall back to default layout (sidebar + 2-column) |

### Error Boundary Implementation

Each widget is wrapped in a React Error Boundary that:
1. Catches any unhandled error during render
2. Displays fallback UI showing widget name and error message
3. Provides a "Retry" button to attempt re-render
4. Reports error via `onError` callback for logging
5. Does NOT propagate to parent — sibling widgets remain functional

## Testing Strategy

### Backend Testing

**Framework**: pytest + pytest-asyncio + httpx (async test client)

**Unit Tests** (example-based):
- Health endpoint response format
- CORS configuration
- Bot registry completeness (6 bots)
- CSV parsing for each known file format
- Signal extraction from state JSON
- Config parameter metadata generation
- Error response formats

**Property-Based Tests** (hypothesis):
- Port validation (Property 1)
- Cache size invariant (Property 2)
- Exponential backoff calculation (Property 4)
- Interval/limit validation (Property 5)
- Bot ID validation (Property 6)
- Equity calculation (Property 8)
- Daily P/L calculation (Property 9)
- Days parameter validation (Property 10)
- File pattern matching (Property 11)
- Trade record transformation — total_value = price × amount (Property 12)
- Ordering invariant (Property 13)
- Limit parameter behavior (Property 14)
- Filter correctness (Property 15)
- Time range validation (Property 16)
- Config atomicity (Property 17)
- Sensitive param exclusion (Property 18)
- Partial data resilience (Property 19)

**Property Test Configuration**:
- Library: `hypothesis` (Python)
- Minimum iterations: 100 per property
- Tag format: `# Feature: trading-dashboard, Property {N}: {title}`

**Integration Tests**:
- WebSocket connection lifecycle (connect, receive cache, receive updates, disconnect)
- Bot start/stop subprocess management
- Binance WebSocket reconnection behavior
- Concurrent request handling (50 simultaneous)
- .env file read/write cycle

### Frontend Testing

**Framework**: Vitest + React Testing Library + MSW (Mock Service Worker)

**Unit Tests**:
- Widget registry registration
- Theme token application (no hardcoded colors)
- Layout engine grid calculation
- WebSocket message parsing
- API client error handling

**Component Tests**:
- Each widget renders with mock data
- Error boundary catches and displays fallback
- Sidebar navigation state management
- Connection status indicators

**Visual/Snapshot Tests**:
- Theme contrast ratios (WCAG 2.1 AA)
- Dark Pro color scheme application
- Chart candle coloring (green bullish, red bearish)

### Test Directory Structure

```
tests/
├── backend/
│   ├── test_health.py
│   ├── test_candles.py
│   ├── test_bots.py
│   ├── test_pnl.py
│   ├── test_trades.py
│   ├── test_alerts.py
│   ├── test_signals.py
│   ├── test_config.py
│   ├── test_price_service.py
│   └── properties/
│       ├── test_prop_validation.py      # Properties 1, 5, 6, 10, 16
│       ├── test_prop_cache.py           # Property 2
│       ├── test_prop_backoff.py         # Property 4
│       ├── test_prop_pnl.py            # Properties 8, 9
│       ├── test_prop_trades.py         # Properties 11, 12, 13, 14, 15
│       ├── test_prop_config.py         # Properties 17, 18
│       └── test_prop_resilience.py     # Property 19
└── frontend/
    ├── components/
    ├── services/
    └── integration/
```
