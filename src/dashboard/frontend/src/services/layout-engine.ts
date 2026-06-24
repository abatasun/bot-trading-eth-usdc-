/**
 * Layout Engine — reads layout.json and computes CSS grid positions for widgets.
 *
 * Responsibilities:
 * - Parse and validate layout.json configuration
 * - Compute grid positions (CSS grid column/row values) for each widget
 * - Fall back to a default layout if config is invalid or missing
 *
 * Default layout: sidebar (col 0, width 3) + main area (col 3, width 9)
 * with 2-column arrangement.
 *
 * Validates: Requirements 14.1, 14.2, 14.3, 14.4, 14.5
 */

import type { LayoutConfig, WidgetPlacement } from '../types';

/** Computed position for a widget in the CSS grid */
export interface ComputedWidgetPosition {
  widget_id: string;
  gridColumn: string; // CSS grid-column value, e.g. "1 / span 3"
  gridRow: string;    // CSS grid-row value, e.g. "1 / span 2"
  visible: boolean;
}

/** Full computed layout result */
export interface ComputedLayout {
  columns: number;
  rows: number;
  widgets: ComputedWidgetPosition[];
  isDefault: boolean; // true if fallback layout was used
}

/** Default layout: sidebar + 2-column main area */
const DEFAULT_LAYOUT: LayoutConfig = {
  grid: { columns: 12, rows: 8 },
  widgets: [
    { widget_id: 'bot_status_panel', row: 0, col: 0, width: 3, height: 3, visible: true },
    { widget_id: 'pnl_widget', row: 3, col: 0, width: 3, height: 2, visible: true },
    { widget_id: 'candlestick_chart', row: 0, col: 3, width: 9, height: 5, visible: true },
    { widget_id: 'trade_table', row: 5, col: 0, width: 6, height: 3, visible: true },
    { widget_id: 'alert_history_panel', row: 5, col: 6, width: 6, height: 3, visible: true },
  ],
};

/**
 * Validates a LayoutConfig object.
 * Returns true if the config is structurally valid.
 */
function isValidLayoutConfig(config: unknown): config is LayoutConfig {
  if (!config || typeof config !== 'object') return false;

  const c = config as Record<string, unknown>;

  // Validate grid
  if (!c.grid || typeof c.grid !== 'object') return false;
  const grid = c.grid as Record<string, unknown>;
  if (
    typeof grid.columns !== 'number' ||
    typeof grid.rows !== 'number' ||
    !Number.isInteger(grid.columns) ||
    !Number.isInteger(grid.rows) ||
    grid.columns < 1 ||
    grid.rows < 1
  ) {
    return false;
  }

  // Validate widgets array
  if (!Array.isArray(c.widgets) || c.widgets.length === 0) return false;

  for (const w of c.widgets) {
    if (!isValidWidgetPlacement(w, grid.columns as number, grid.rows as number)) {
      return false;
    }
  }

  return true;
}

/**
 * Validates a single widget placement entry.
 */
function isValidWidgetPlacement(
  w: unknown,
  maxColumns: number,
  maxRows: number
): w is WidgetPlacement {
  if (!w || typeof w !== 'object') return false;

  const p = w as Record<string, unknown>;

  if (typeof p.widget_id !== 'string' || p.widget_id.length === 0) return false;
  if (typeof p.row !== 'number' || !Number.isInteger(p.row) || p.row < 0) return false;
  if (typeof p.col !== 'number' || !Number.isInteger(p.col) || p.col < 0) return false;
  if (typeof p.width !== 'number' || !Number.isInteger(p.width) || p.width < 1) return false;
  if (typeof p.height !== 'number' || !Number.isInteger(p.height) || p.height < 1) return false;
  if (typeof p.visible !== 'boolean') return false;

  // Check bounds: widget must fit within the grid
  if (p.col + p.width > maxColumns) return false;
  if (p.row + p.height > maxRows) return false;

  return true;
}

/**
 * Compute CSS grid positions from a list of widget placements.
 * CSS grid uses 1-based indexing, so we add 1 to row/col.
 */
function computePositions(config: LayoutConfig): ComputedWidgetPosition[] {
  return config.widgets.map((w) => ({
    widget_id: w.widget_id,
    // CSS grid-column is 1-based: col 0 in config → grid-column starts at 1
    gridColumn: `${w.col + 1} / span ${w.width}`,
    // CSS grid-row is 1-based: row 0 in config → grid-row starts at 1
    gridRow: `${w.row + 1} / span ${w.height}`,
    visible: w.visible,
  }));
}

/**
 * Load and compute the dashboard layout.
 *
 * Validates the provided config and computes CSS grid positions.
 * If the config is invalid or null/undefined, falls back to the default layout.
 *
 * @param config - Layout config object (typically imported from layout.json)
 * @returns Computed layout with CSS grid positions for each widget
 */
export function computeLayout(config?: unknown): ComputedLayout {
  if (config !== undefined && config !== null && isValidLayoutConfig(config)) {
    return {
      columns: config.grid.columns,
      rows: config.grid.rows,
      widgets: computePositions(config),
      isDefault: false,
    };
  }

  // Invalid or missing config → fall back to default
  return {
    columns: DEFAULT_LAYOUT.grid.columns,
    rows: DEFAULT_LAYOUT.grid.rows,
    widgets: computePositions(DEFAULT_LAYOUT),
    isDefault: true,
  };
}

/**
 * Get the default layout configuration.
 * Useful when you need to reset or compare against defaults.
 */
export function getDefaultLayout(): ComputedLayout {
  return {
    columns: DEFAULT_LAYOUT.grid.columns,
    rows: DEFAULT_LAYOUT.grid.rows,
    widgets: computePositions(DEFAULT_LAYOUT),
    isDefault: true,
  };
}

/**
 * Validate a layout config without computing positions.
 * Returns true if the config is valid, false otherwise.
 */
export function validateLayoutConfig(config: unknown): config is LayoutConfig {
  return isValidLayoutConfig(config);
}
