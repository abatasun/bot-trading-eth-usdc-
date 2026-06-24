/**
 * Widget Registry — registers all dashboard widgets.
 *
 * Each widget is registered with:
 * - name: unique identifier (alphanumeric + underscore, 1–64 chars)
 * - component: the React component
 * - defaultSize: { columns, rows } matching layout.json placements
 * - dataDependencies: array of data stream identifiers the widget needs
 *
 * Adding a new widget requires only:
 * 1. Creating the widget component file in this directory
 * 2. Adding a registerWidget() call below
 *
 * No widget imports from another widget — each is self-contained.
 *
 * Validates: Requirements 13.1, 13.2, 13.3, 13.4, 12.7
 */

import { registerWidget } from '../services/registry';
import { CandlestickChart } from './CandlestickChart';
import { BotStatusPanel } from './BotStatusPanel';
import { PnLWidget } from './PnLWidget';
import { TradeTable } from './TradeTable';
import { AlertHistoryPanel } from './AlertHistoryPanel';

/**
 * Register all dashboard widgets.
 * Call this once at app startup before rendering the WidgetGrid.
 */
export function registerAllWidgets(): void {
  registerWidget({
    name: 'candlestick_chart',
    component: CandlestickChart,
    defaultSize: { columns: 9, rows: 5 },
    dataDependencies: ['ws_price', 'api_candles', 'api_signals', 'api_signals_bottom'],
  });

  registerWidget({
    name: 'bot_status_panel',
    component: BotStatusPanel,
    defaultSize: { columns: 3, rows: 3 },
    dataDependencies: ['ws_bots', 'api_bots'],
  });

  registerWidget({
    name: 'pnl_widget',
    component: PnLWidget,
    defaultSize: { columns: 3, rows: 2 },
    dataDependencies: ['api_pnl'],
  });

  registerWidget({
    name: 'trade_table',
    component: TradeTable,
    defaultSize: { columns: 6, rows: 3 },
    dataDependencies: ['api_trades'],
  });

  registerWidget({
    name: 'alert_history_panel',
    component: AlertHistoryPanel,
    defaultSize: { columns: 6, rows: 3 },
    dataDependencies: ['api_alerts'],
  });
}
