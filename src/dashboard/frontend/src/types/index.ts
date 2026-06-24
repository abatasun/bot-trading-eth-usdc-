/**
 * Shared TypeScript types for the Trading Dashboard frontend.
 */

// Candle data
export interface Candle {
  timestamp: number; // Unix ms
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

// Bot status
export interface BotInfo {
  bot_id: string;
  name: string;
  status: 'running' | 'stopped' | 'unknown';
  uptime_seconds: number;
  last_activity: number | null;
  mode: 'paper' | 'live';
  error_reason?: string;
}

// WebSocket messages
export type WSMessage =
  | { type: 'candle'; data: Candle }
  | { type: 'candles_init'; data: Candle[] }
  | { type: 'status'; connected: boolean }
  | { type: 'bot_update'; data: BotInfo };

// Layout config
export interface LayoutConfig {
  grid: { columns: number; rows: number };
  widgets: WidgetPlacement[];
}

export interface WidgetPlacement {
  widget_id: string;
  row: number;
  col: number;
  width: number;
  height: number;
  visible: boolean;
}

// Widget registry
export interface WidgetRegistration {
  name: string;
  component: React.FC<WidgetProps>;
  defaultSize: { columns: number; rows: number };
  dataDependencies: string[];
}

export interface WidgetProps {
  dataSource: string;
  width: number;
  height: number;
  onError: (error: Error) => void;
}

// Trade
export interface Trade {
  timestamp: string; // ISO 8601 UTC
  bot_name: string;
  action: 'buy' | 'sell';
  price: number;
  amount: number;
  total_value: number;
}

// P/L
export interface DailyPnL {
  date: string; // YYYY-MM-DD
  pnl_usd: number;
  equity_start: number;
  equity_end: number;
}

export interface WeeklyPnL {
  pnl_usd: number;
  equity_start: number;
  equity_end: number;
  start_date: string;
  end_date: string;
}

export interface PnLResponse {
  daily_pnl: DailyPnL[];
  weekly_pnl: WeeklyPnL;
  data_available: boolean;
}

// Alert
export type AlertSeverity = 'info' | 'warning' | 'critical';
export type AlertType = 'bottom_detected' | 'macro_bottom' | 'rsi_divergence';

export interface Alert {
  timestamp: string; // ISO 8601 UTC
  type: AlertType;
  asset: string;
  message: string;
  severity: AlertSeverity;
}

// Signal
export type SignalType = 'buy' | 'sell';

export interface Signal {
  timestamp: string; // ISO 8601 UTC
  type: SignalType;
  price: number;
  bot_source: string;
  reason: string;
}

// Bottom Signal
export interface BottomSignal {
  timestamp: string; // ISO 8601 UTC
  asset: string;
  confluence_score: number;
  signals_detail: Record<string, unknown>[];
  alert_fired: boolean;
}

// Bot parameter metadata
export interface ParamMeta {
  name: string;
  type: string; // "int" | "float" | "bool" | "str"
  value: string | number | boolean;
  default: string | number | boolean;
  min: number | null;
  max: number | null;
  description: string;
}

// Config update result
export interface ConfigUpdateResult {
  bot_id: string;
  updated_params: string[];
  reload_confirmed: boolean;
  warning: string | null;
}

// Health check
export interface HealthResponse {
  status: string;
  timestamp: string;
}
