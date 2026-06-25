# Implementation Plan: Trading Dashboard

## Overview

Trading Dashboard terdiri dari FastAPI backend (Python) dan React TypeScript frontend yang berjalan secara lokal. Backend menyediakan REST API dan WebSocket untuk data bot, harga real-time, trade history, dan kontrol bot lifecycle. Frontend menampilkan dashboard dengan widget modular, candlestick chart, dan kontrol interaktif. Implementasi dilakukan secara incremental: backend core → services → API endpoints → frontend core → widgets → integration.

## Tasks

- [x] 1. Set up backend project structure and core configuration
  - [x] 1.1 Create backend directory structure and entry point
    - Create `src/dashboard/backend/` directory with `__init__.py`, `main.py`, `config.py`
    - Create `src/dashboard/backend/services/` directory with `__init__.py`
    - Create `src/dashboard/backend/routers/` directory with `__init__.py`
    - Create `src/dashboard/backend/models/` directory with `__init__.py`
    - Add FastAPI, uvicorn, pydantic-settings, websockets, httpx to requirements
    - _Requirements: 1.1, 18.1, 18.2, 19.1_

  - [x] 1.2 Implement AppConfig and FastAPI application setup
    - Implement `AppConfig(BaseSettings)` in `config.py` with `dashboard_port` (default 8000, range 1024–65535) and `dashboard_cors_origin` (default `http://localhost:3000`)
    - Implement port validation: reject non-integer or out-of-range values with non-zero exit code and descriptive log
    - Configure CORS middleware with configurable origin, allowing GET/POST/PUT/DELETE/OPTIONS
    - Support `DASHBOARD_PORT` and `DASHBOARD_CORS_ORIGIN` environment variables
    - _Requirements: 1.1, 1.2, 1.4, 1.6, 1.7_

  - [x] 1.3 Implement health endpoint and error models
    - Implement `GET /api/health` returning `{"status": "ok", "timestamp": "<ISO 8601 UTC>"}`
    - Define Pydantic models: `HealthResponse`, `ErrorResponse`, `FileError`
    - _Requirements: 1.3, 1.5_

  - [ ]* 1.4 Write property test for port configuration validation
    - **Property 1: Port configuration validation**
    - **Validates: Requirements 1.2, 1.6**

- [x] 2. Implement data models and backend services
  - [x] 2.1 Define all Pydantic data models
    - Implement `Candle`, `CandleInterval`, `BotStatus`, `BotInfo`, `Trade`, `DailyPnL`, `WeeklyPnL`, `PnLResponse`, `Alert`, `AlertSeverity`, `AlertType`, `Signal`, `SignalType`, `BottomSignal`, `ParamMeta`, `ConfigUpdateResult` in `src/dashboard/backend/models/`
    - _Requirements: 2.4, 4.4, 6.1, 7.3, 8.3, 9.1, 10.3, 11.3_

  - [x] 2.2 Implement Price Service with Binance WebSocket and cache
    - Create `src/dashboard/backend/services/price_service.py`
    - Implement Binance WebSocket connection to `wss://stream.binance.com/ws/ethusdc@kline_1m`
    - Implement in-memory cache: `_cache` dict (6 intervals × 1000 candles) and `_ws_cache_1m` (500 candles)
    - Implement exponential backoff reconnection (1s base, 60s max) on disconnect
    - Implement client subscription management (max 50 clients)
    - Broadcast new candle to all clients within 500ms
    - Send status message `{"type": "status", "connected": false}` on upstream disconnect
    - On new client connect: send cached candles + current connection status
    - Fetch historical candles from Binance REST `/api/v3/klines` for all 6 intervals at startup
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 3.6_

  - [ ]* 2.3 Write property test for candle cache size invariant
    - **Property 2: Candle cache size invariant**
    - **Validates: Requirements 2.6**

  - [ ]* 2.4 Write property test for exponential backoff calculation
    - **Property 4: Exponential backoff calculation**
    - **Validates: Requirements 2.5, 20.3**

  - [x] 2.5 Implement Bot Manager with process monitoring and lifecycle control
    - Create `src/dashboard/backend/services/bot_manager.py`
    - Define `BOT_REGISTRY` with 6 bots: accumulator_swing, bottom_detector_multi, bottom_detector_macro, rsi_divergence, alerts, monitor_daemon
    - Implement process status check every 5 seconds
    - Implement `start_bot`: launch .bat file as subprocess, record PID, detect early exit (2s)
    - Implement `stop_bot`: send terminate signal, wait 10s, force kill process tree
    - Implement WebSocket `/ws/bots` for status change notifications (within 1s)
    - Handle unknown status with `error_reason` field
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8_

  - [ ]* 2.6 Write property test for bot ID validation and conflict detection
    - **Property 6: Bot ID validation and conflict detection**
    - **Validates: Requirements 5.5, 5.7, 9.6**

  - [ ]* 2.7 Write property test for bot start command mapping
    - **Property 7: Bot start command mapping**
    - **Validates: Requirements 5.3**

- [x] 3. Checkpoint - Backend core services
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Implement Trade Store, Alert Store, and Signal Service
  - [x] 4.1 Implement Trade Store with CSV parsing and P/L calculation
    - Create `src/dashboard/backend/services/trade_store.py`
    - Implement file discovery: match `*_paper.csv`, `*_trades.csv`, `trades_history.csv` in `logs/`
    - Parse CSV files with columns `ts_utc`, `price`, `eth_balance`, `usdc_balance` (and trade-specific columns)
    - Implement `get_trades(limit, bot)`: return trades sorted by timestamp descending
    - Derive `bot_name` from CSV filename, compute `total_value = price × amount`
    - Implement `get_pnl(days)`: calculate daily P/L as equity difference (first vs last record per day)
    - Implement equity formula: `(eth_balance × price) + usdc_balance`
    - Implement weekly P/L: Monday 00:00 UTC to latest record
    - Handle missing days (P/L = 0, carry forward last known equity)
    - Return `data_available: false` when no valid CSV files found
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.8, 6.9, 7.1, 7.2, 7.3, 7.4, 7.6, 7.7, 7.8_

  - [ ]* 4.2 Write property tests for Trade Store
    - **Property 8: Equity calculation formula**
    - **Property 9: Daily P/L calculation**
    - **Property 11: Trade file discovery pattern**
    - **Property 12: Trade record transformation (total_value = price × amount)**
    - **Property 13: Trade ordering (timestamp descending)**
    - **Validates: Requirements 6.3, 6.4, 6.5, 7.2, 7.3, 7.7**

  - [x] 4.3 Implement Alert Store
    - Create `src/dashboard/backend/services/alert_store.py`
    - Read alert data from log files in `logs/` directory
    - Return alerts with fields: timestamp, type (bottom_detected, macro_bottom, rsi_divergence), asset, message, severity
    - Support filtering by type and limit (default 50, max 200)
    - Sort by timestamp descending
    - Return empty array if no alert files found
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6_

  - [x] 4.4 Implement Signal Service
    - Create `src/dashboard/backend/services/signal_service.py`
    - Read signals from trade history CSV and bot state JSON files
    - Extract buy/sell actions with timestamp, type, price, bot_source, reason (max 200 chars)
    - Support `from`/`to` timestamp filtering (inclusive)
    - Implement `get_bottom_signals()`: read confluence_score from `logs/bottom_detector_state_*.json` and `logs/macro_bottom_state_*.json`
    - Return signals sorted by timestamp descending, max 500
    - Handle missing/invalid files gracefully (return empty array for that source)
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.6, 10.7, 11.1, 11.2, 11.3_

  - [ ]* 4.5 Write property tests for validation and filtering
    - **Property 5: Candle interval and limit validation**
    - **Property 10: P/L days parameter validation**
    - **Property 14: Limit parameter behavior**
    - **Property 15: Filter parameter correctness**
    - **Property 16: Signal time range validation**
    - **Validates: Requirements 3.2, 3.3, 3.4, 3.5, 6.6, 6.7, 7.4, 7.5, 8.4, 8.5, 10.4, 10.7**

- [x] 5. Implement Config Manager and remaining backend services
  - [x] 5.1 Implement Config Manager
    - Create `src/dashboard/backend/services/config_manager.py`
    - Define `SENSITIVE_PARAMS = frozenset({"PRIVATE_KEY", "TELEGRAM_BOT_TOKEN"})`
    - Implement `get_config(bot_id)`: read `.env`, return parameter metadata (name, type, value, default, min, max, description), exclude sensitive params
    - Implement `update_config(bot_id, params)`: validate all params, atomic write (.env.tmp → rename), reject sensitive params with 403
    - Implement bot reload notification with 10s timeout
    - Handle write failures: rollback, return 500
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9_

  - [ ]* 5.2 Write property tests for Config Manager
    - **Property 17: Configuration atomicity**
    - **Property 18: Sensitive parameter exclusion**
    - **Validates: Requirements 9.2, 9.3, 9.8**

  - [ ]* 5.3 Write property test for partial data resilience
    - **Property 19: Partial data resilience**
    - **Validates: Requirements 20.2**

- [x] 6. Implement API routers and wire backend together
  - [x] 6.1 Implement candles router
    - Create `src/dashboard/backend/routers/candles.py`
    - `GET /api/candles` with `interval` (default 1h) and `limit` (default 200, max 1000) params
    - Validate interval against {1m, 5m, 15m, 1h, 4h, 1d}, return 422 for invalid
    - Validate limit (1–1000), return 422 for invalid
    - Add `X-Data-Stale: true` header when serving from stale cache
    - Return 503 when no cache and Binance unavailable
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.7, 3.8_

  - [x] 6.2 Implement bots router
    - Create `src/dashboard/backend/routers/bots.py`
    - `GET /api/bots`: return all bot statuses
    - `POST /api/bots/{bot_id}/start`: start bot, return 200/404/409/500
    - `POST /api/bots/{bot_id}/stop`: stop bot, return 200/404/409/500
    - `GET /api/bots/{bot_id}/config`: return config metadata
    - `PUT /api/bots/{bot_id}/config`: update config with validation
    - _Requirements: 4.1, 5.1, 5.2, 5.5, 5.6, 5.7, 5.8, 9.1, 9.2, 9.3, 9.4, 9.6, 9.7, 9.8_

  - [x] 6.3 Implement trades, alerts, signals, and PnL routers
    - Create `src/dashboard/backend/routers/trades.py`: `GET /api/trades` with limit (1–500, default 50) and bot filter
    - Create `src/dashboard/backend/routers/alerts.py`: `GET /api/alerts` with limit (1–200, default 50) and type filter
    - Create `src/dashboard/backend/routers/signals.py`: `GET /api/signals` with from/to filter, `GET /api/signals/bottom`
    - Create `src/dashboard/backend/routers/pnl.py`: `GET /api/pnl` with days param (1–90, default 7)
    - _Requirements: 6.1, 6.6, 6.7, 6.8, 7.1, 7.4, 7.5, 7.6, 7.8, 8.1, 8.4, 8.5, 10.1, 10.4, 10.7, 11.1_

  - [x] 6.4 Implement WebSocket endpoints and wire main.py
    - Add WebSocket route `/ws/price` to main app (delegates to PriceService)
    - Add WebSocket route `/ws/bots` to main app (delegates to BotManager)
    - Wire all routers into FastAPI app in `main.py`
    - Add startup/shutdown events for PriceService and BotManager
    - Enable OpenAPI docs at `/docs`
    - _Requirements: 2.1, 4.3, 18.1, 19.1_

  - [ ]* 6.5 Write unit tests for API routers
    - Test health endpoint response format
    - Test CORS configuration
    - Test parameter validation (422 responses)
    - Test error responses (404, 409, 500, 503)
    - Test concurrent request handling (up to 50 simultaneous)
    - _Requirements: 1.3, 1.4, 1.5, 20.4_

- [x] 7. Checkpoint - Backend complete
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Set up frontend project structure
  - [x] 8.1 Initialize React TypeScript project
    - Create `src/dashboard/frontend/` with Create React App or Vite (TypeScript template)
    - Install dependencies: react, react-dom, react-router-dom, lightweight-charts (TradingView), axios
    - Create directory structure: `src/components/`, `src/widgets/`, `src/services/`, `src/theme/`, `src/config/`, `src/types/`
    - _Requirements: 17.1, 17.2_

  - [x] 8.2 Implement TypeScript type definitions
    - Create `src/dashboard/frontend/src/types/index.ts`
    - Define interfaces: `Candle`, `BotInfo`, `Trade`, `DailyPnL`, `WeeklyPnL`, `PnLResponse`, `Alert`, `Signal`, `BottomSignal`, `ParamMeta`, `WSMessage`, `LayoutConfig`, `WidgetPlacement`, `WidgetRegistration`, `WidgetProps`
    - _Requirements: 13.1, 13.4, 14.4_

  - [x] 8.3 Implement Dark Pro theme configuration
    - Create `src/dashboard/frontend/src/theme/theme.ts`
    - Define all colors: dark background (luminance ≤15%), surface (10–20%), profit green (hue 120–160°, saturation ≥70%), loss red (hue 0–15° or 345–360°, saturation ≥70%)
    - Define text colors: primary (luminance ≥80%), secondary (50–70%)
    - Define font stacks: monospace (JetBrains Mono, Fira Code, Consolas, monospace) for numbers, sans-serif (Inter, Roboto, system-ui, sans-serif) for labels
    - Ensure WCAG 2.1 AA contrast ratios (4.5:1 for <18px, 3:1 for ≥18px)
    - Create ThemeProvider component that applies theme globally
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 12.9_

- [x] 9. Implement frontend services and core infrastructure
  - [x] 9.1 Implement WebSocket Manager service
    - Create `src/dashboard/frontend/src/services/websocket.ts`
    - Implement connection to `/ws/price` and `/ws/bots`
    - Implement exponential backoff reconnection (1s base, 30s max)
    - Track connection status (connected/disconnected/reconnecting)
    - Show stale-data indicator after 30s disconnect with last-update timestamp
    - Clear indicators and reload data on reconnection
    - _Requirements: 17.3, 17.4, 17.5, 20.3, 20.6, 20.7_

  - [x] 9.2 Implement REST API client service
    - Create `src/dashboard/frontend/src/services/api.ts`
    - Implement typed API methods for all endpoints (health, candles, bots, trades, alerts, signals, pnl, config)
    - Handle error responses and timeouts (10s)
    - _Requirements: 17.3, 18.4_

  - [x] 9.3 Implement Widget Registry and Layout Engine
    - Create `src/dashboard/frontend/src/services/registry.ts`
    - Implement widget registration: name (1–64 chars), defaultSize (columns 1–12, rows 1–8), dataDependencies
    - Create `src/dashboard/frontend/src/services/layout-engine.ts`
    - Read `layout.json` and compute grid positions
    - Fall back to default layout (sidebar + 2-column) if config invalid/missing
    - _Requirements: 13.1, 13.3, 13.4, 14.1, 14.2, 14.3, 14.4, 14.5_

  - [x] 9.4 Implement Error Boundary component
    - Create `src/dashboard/frontend/src/components/ErrorBoundary.tsx`
    - Catch unhandled errors during widget render
    - Display fallback UI with widget name, error message, and Retry button
    - Report error via `onError` callback
    - Ensure sibling widgets remain functional
    - _Requirements: 13.5, 20.1_

  - [ ]* 9.5 Write unit tests for frontend services
    - Test WebSocket message parsing
    - Test API client error handling
    - Test widget registry registration
    - Test layout engine grid calculation
    - Test error boundary catches and displays fallback
    - _Requirements: 13.5, 17.3, 20.1_

- [x] 10. Implement frontend widgets
  - [x] 10.1 Implement Candlestick Chart widget
    - Create `src/dashboard/frontend/src/widgets/CandlestickChart.tsx`
    - Use TradingView Lightweight Charts library
    - Display OHLC candlestick with green (bullish) and red (bearish) candles
    - Support timeframe selection: 1m, 5m, 15m, 1H, 4H, 1D (default 5m)
    - Implement zoom/pan (10–500 candles visible)
    - Display volume bars (max 20% height)
    - Support EMA overlay (9, 21) and Bollinger Bands (20, 2σ) with toggle
    - Live update last candle via WebSocket within 500ms
    - Show crosshair with OHLCV tooltip (2 decimal places)
    - Load 100+ historical candles on first open
    - Show disconnection indicator and reconnect (5s interval, max 5 attempts)
    - _Requirements: 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9_

  - [x] 10.2 Implement Signal Overlay on chart
    - Integrate signal markers into CandlestickChart
    - Green triangle up for buy signals, red triangle down for sell signals
    - Yellow diamond for bottom detector signals (when confluence_score > threshold)
    - Position markers at correct time/price coordinates
    - _Requirements: 10.5, 11.4_

  - [x] 10.3 Implement Bot Status Panel widget
    - Create `src/dashboard/frontend/src/widgets/BotStatusPanel.tsx`
    - Display 6 bots with name, status (running/stopped/unknown), uptime, last activity, mode
    - Implement start/stop buttons with confirmation
    - Real-time status updates via WebSocket `/ws/bots`
    - Show error_reason for unknown status
    - _Requirements: 4.1, 4.4, 5.1, 5.2, 5.5, 5.6_

  - [x] 10.4 Implement PnL Widget
    - Create `src/dashboard/frontend/src/widgets/PnLWidget.tsx`
    - Display daily P/L (last 7 days) and weekly P/L
    - Show equity_start, equity_end, pnl_usd for each period
    - Use green for profit, red for loss
    - Handle `data_available: false` gracefully
    - _Requirements: 6.1, 6.8_

  - [x] 10.5 Implement Trade Table widget
    - Create `src/dashboard/frontend/src/widgets/TradeTable.tsx`
    - Display trades in paginated table: timestamp, bot_name, action, price, amount, total_value
    - Support bot filter dropdown
    - Color-code buy (green) and sell (red) actions
    - _Requirements: 7.1, 7.3, 7.4, 7.6_

  - [x] 10.6 Implement Alert History Panel widget
    - Create `src/dashboard/frontend/src/widgets/AlertHistoryPanel.tsx`
    - Display alerts: timestamp, type, asset, message, severity
    - Support type filter
    - Color-code severity (info/warning/critical)
    - _Requirements: 8.1, 8.3, 8.4, 8.5_

- [x] 11. Implement Sidebar, App Shell, and Layout
  - [x] 11.1 Implement Sidebar Navigation
    - Create `src/dashboard/frontend/src/components/Sidebar.tsx`
    - Fixed-width sidebar on left side
    - Menu items: Overview (default), Bots, Trades, Alerts, Settings
    - Active item highlight
    - Show summary at bottom: running bot count, today's P/L
    - Navigate without full page reload (React Router)
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5_

  - [x] 11.2 Implement App Shell with routing and layout config
    - Create `src/dashboard/frontend/src/App.tsx`
    - Set up React Router for views (Overview, Bots, Trades, Alerts, Settings)
    - Create `src/dashboard/frontend/src/config/layout.json` with default widget placements
    - Integrate ThemeProvider, LayoutEngine, WidgetGrid, ErrorBoundaries
    - Show connection status banner (connected/disconnected/reconnecting)
    - _Requirements: 14.1, 14.2, 14.3, 14.5, 15.3, 17.4, 17.5_

  - [x] 11.3 Register all widgets and wire layout
    - Register all 6 widgets in widget registry with name, defaultSize, dataDependencies
    - Wire WidgetGrid to render widgets based on layout.json
    - Ensure no widget imports from another widget (self-contained)
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 12.7_

  - [ ]* 11.4 Write component tests for widgets and error boundary
    - Test each widget renders with mock data
    - Test error boundary catches and displays fallback
    - Test sidebar navigation state
    - Test connection status indicators
    - Test theme token application (no hardcoded colors)
    - **Property 20: Widget error isolation**
    - **Validates: Requirements 13.5, 20.1**

- [x] 12. Checkpoint - Frontend complete
  - Ensure all tests pass, ask the user if questions arise.

- [x] 13. Integration, startup script, and final wiring
  - [x] 13.1 Create dashboard startup batch file
    - Create `dashboard.bat` in project root
    - Check Python dependencies installed (FastAPI, uvicorn, etc.)
    - Check Node.js dependencies installed (node_modules exists)
    - Start backend (`python -m src.dashboard.backend.main`) and frontend (`npm start`) together
    - Display clear error messages with install instructions if dependencies missing
    - _Requirements: 19.1, 19.2, 19.3, 19.4, 19.5_

  - [x] 13.2 Implement Bot Settings view in frontend
    - Create Settings view that displays bot config parameters via `GET /api/bots/{bot_id}/config`
    - Implement form for editing parameters with validation (type, min, max)
    - Submit changes via `PUT /api/bots/{bot_id}/config`
    - Show success/error/warning (reload not confirmed) feedback
    - Hide sensitive parameters (PRIVATE_KEY, TELEGRAM_BOT_TOKEN)
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.8, 9.9_

  - [ ]* 13.3 Write integration tests for WebSocket and API flows
    - Test WebSocket connection lifecycle (connect, receive cache, receive updates, disconnect)
    - Test frontend-backend REST communication with mock server (MSW)
    - Test reconnection behavior with exponential backoff
    - _Requirements: 2.1, 2.2, 2.5, 17.3, 20.3_

- [x] 14. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document
- Unit tests validate specific examples and edge cases
- Backend uses Python (FastAPI + hypothesis for property tests + pytest)
- Frontend uses TypeScript (React + Vitest + React Testing Library + MSW)
- TradingView Lightweight Charts library is used for the candlestick chart widget
- All data is file-based (CSV logs, JSON state files, .env) — no database required

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3", "8.1"] },
    { "id": 2, "tasks": ["1.4", "2.1", "8.2", "8.3"] },
    { "id": 3, "tasks": ["2.2", "2.5", "9.1", "9.2", "9.3", "9.4"] },
    { "id": 4, "tasks": ["2.3", "2.4", "2.6", "2.7", "9.5"] },
    { "id": 5, "tasks": ["4.1", "4.3", "4.4", "5.1"] },
    { "id": 6, "tasks": ["4.2", "4.5", "5.2", "5.3"] },
    { "id": 7, "tasks": ["6.1", "6.2", "6.3"] },
    { "id": 8, "tasks": ["6.4", "6.5"] },
    { "id": 9, "tasks": ["10.1", "10.3", "10.4", "10.5", "10.6"] },
    { "id": 10, "tasks": ["10.2", "11.1"] },
    { "id": 11, "tasks": ["11.2", "11.3", "13.2"] },
    { "id": 12, "tasks": ["11.4", "13.1"] },
    { "id": 13, "tasks": ["13.3"] }
  ]
}
```
