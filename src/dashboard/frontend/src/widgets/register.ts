/**
 * Widget Registration — registers all dashboard widgets in the registry.
 *
 * Import this module once at app startup to make all widgets available
 * to the LayoutEngine and WidgetGrid.
 *
 * Adding a new widget requires only:
 * 1. Creating the widget component file
 * 2. Adding a registerWidget() call here
 *
 * Requirements: 13.1, 13.2, 13.3, 13.4
 */

import { registerWidget } from '../services/registry';
import { CandlestickChart } from './CandlestickChart';
import { BotStatusPanel } from './BotStatusPanel';
import { PnLWidget } from './PnLWidget';
import { TradeTable } from './TradeTable';
import { AlertHistoryPanel } from './AlertHistoryPanel';

// Register all 6 widgets with their default sizes and data dependencies

registerWidget({
  name: 'candlestick_chart',
  component: CandlestickChart,
  defaultSize: { columns: 9, rows: 5 },
  dataDependencies: ['ws/price', 'api/candles', 'api/signals'],
});

registerWidget({
  name: 'bot_status_panel',
  component: BotStatusPanel,
  defaultSize: { columns: 3, rows: 3 },
  dataDependencies: ['ws/bots', 'api/bots'],
});

registerWidget({
  name: 'pnl_widget',
  component: PnLWidget,
  defaultSize: { columns: 3, rows: 2 },
  dataDependencies: ['api/pnl'],
});

registerWidget({
  name: 'trade_table',
  component: TradeTable,
  defaultSize: { columns: 6, rows: 3 },
  dataDependencies: ['api/trades'],
});

registerWidget({
  name: 'alert_history_panel',
  component: AlertHistoryPanel,
  defaultSize: { columns: 6, rows: 3 },
  dataDependencies: ['api/alerts'],
});
