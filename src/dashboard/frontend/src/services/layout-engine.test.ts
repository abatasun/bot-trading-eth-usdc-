/**
 * Tests for Layout Engine service.
 *
 * Validates: Requirements 14.1, 14.2, 14.3, 14.4, 14.5
 *
 * @vitest-environment node
 */

import { describe, it, expect } from 'vitest';
import {
  computeLayout,
  getDefaultLayout,
  validateLayoutConfig,
} from './layout-engine';
import type { LayoutConfig } from '../types';

const VALID_CONFIG: LayoutConfig = {
  grid: { columns: 12, rows: 8 },
  widgets: [
    { widget_id: 'candlestick_chart', row: 0, col: 3, width: 9, height: 5, visible: true },
    { widget_id: 'bot_status_panel', row: 0, col: 0, width: 3, height: 3, visible: true },
    { widget_id: 'pnl_widget', row: 3, col: 0, width: 3, height: 2, visible: true },
    { widget_id: 'trade_table', row: 5, col: 0, width: 6, height: 3, visible: true },
    { widget_id: 'alert_history_panel', row: 5, col: 6, width: 6, height: 3, visible: true },
  ],
};

describe('Layout Engine', () => {
  describe('computeLayout with valid config', () => {
    it('computes grid positions from valid layout config', () => {
      const result = computeLayout(VALID_CONFIG);
      expect(result.isDefault).toBe(false);
      expect(result.columns).toBe(12);
      expect(result.rows).toBe(8);
      expect(result.widgets).toHaveLength(5);
    });

    it('converts 0-based config positions to 1-based CSS grid values', () => {
      const result = computeLayout(VALID_CONFIG);
      // candlestick_chart: col 3, width 9 → gridColumn "4 / span 9"
      const chart = result.widgets.find((w) => w.widget_id === 'candlestick_chart');
      expect(chart).toBeDefined();
      expect(chart!.gridColumn).toBe('4 / span 9');
      expect(chart!.gridRow).toBe('1 / span 5');
    });

    it('computes sidebar widget position correctly', () => {
      const result = computeLayout(VALID_CONFIG);
      // bot_status_panel: col 0, row 0, width 3, height 3
      const panel = result.widgets.find((w) => w.widget_id === 'bot_status_panel');
      expect(panel).toBeDefined();
      expect(panel!.gridColumn).toBe('1 / span 3');
      expect(panel!.gridRow).toBe('1 / span 3');
    });

    it('preserves visibility flag', () => {
      const config: LayoutConfig = {
        grid: { columns: 12, rows: 8 },
        widgets: [
          { widget_id: 'hidden_widget', row: 0, col: 0, width: 3, height: 3, visible: false },
        ],
      };
      const result = computeLayout(config);
      expect(result.widgets[0].visible).toBe(false);
    });

    it('handles a minimal single-widget config', () => {
      const config: LayoutConfig = {
        grid: { columns: 4, rows: 4 },
        widgets: [
          { widget_id: 'solo', row: 0, col: 0, width: 4, height: 4, visible: true },
        ],
      };
      const result = computeLayout(config);
      expect(result.isDefault).toBe(false);
      expect(result.columns).toBe(4);
      expect(result.rows).toBe(4);
      expect(result.widgets[0].gridColumn).toBe('1 / span 4');
      expect(result.widgets[0].gridRow).toBe('1 / span 4');
    });
  });

  describe('computeLayout fallback to default', () => {
    it('returns default layout when config is undefined', () => {
      const result = computeLayout(undefined);
      expect(result.isDefault).toBe(true);
      expect(result.columns).toBe(12);
      expect(result.rows).toBe(8);
      expect(result.widgets.length).toBeGreaterThan(0);
    });

    it('returns default layout when config is null', () => {
      const result = computeLayout(null);
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when config is empty object', () => {
      const result = computeLayout({});
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when grid is missing', () => {
      const result = computeLayout({ widgets: [] });
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when widgets array is empty', () => {
      const result = computeLayout({ grid: { columns: 12, rows: 8 }, widgets: [] });
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when grid columns is invalid', () => {
      const result = computeLayout({
        grid: { columns: 0, rows: 8 },
        widgets: [{ widget_id: 'x', row: 0, col: 0, width: 1, height: 1, visible: true }],
      });
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when grid rows is invalid', () => {
      const result = computeLayout({
        grid: { columns: 12, rows: -1 },
        widgets: [{ widget_id: 'x', row: 0, col: 0, width: 1, height: 1, visible: true }],
      });
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when widget exceeds grid bounds', () => {
      const result = computeLayout({
        grid: { columns: 12, rows: 8 },
        widgets: [
          { widget_id: 'overflow', row: 0, col: 10, width: 5, height: 1, visible: true },
        ],
      });
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when widget has negative row', () => {
      const result = computeLayout({
        grid: { columns: 12, rows: 8 },
        widgets: [
          { widget_id: 'neg', row: -1, col: 0, width: 3, height: 3, visible: true },
        ],
      });
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when widget_id is empty', () => {
      const result = computeLayout({
        grid: { columns: 12, rows: 8 },
        widgets: [
          { widget_id: '', row: 0, col: 0, width: 3, height: 3, visible: true },
        ],
      });
      expect(result.isDefault).toBe(true);
    });

    it('returns default layout when visible is not boolean', () => {
      const result = computeLayout({
        grid: { columns: 12, rows: 8 },
        widgets: [
          { widget_id: 'x', row: 0, col: 0, width: 3, height: 3, visible: 'yes' },
        ],
      });
      expect(result.isDefault).toBe(true);
    });
  });

  describe('default layout structure', () => {
    it('has sidebar widgets (col 0, width 3)', () => {
      const layout = getDefaultLayout();
      const sidebarWidgets = layout.widgets.filter(
        (w) => w.gridColumn.startsWith('1 / span 3')
      );
      expect(sidebarWidgets.length).toBeGreaterThanOrEqual(2);
    });

    it('has main area widgets (col 3+)', () => {
      const layout = getDefaultLayout();
      const mainWidgets = layout.widgets.filter(
        (w) => !w.gridColumn.startsWith('1 / span 3')
      );
      expect(mainWidgets.length).toBeGreaterThanOrEqual(1);
    });

    it('uses 12-column grid', () => {
      const layout = getDefaultLayout();
      expect(layout.columns).toBe(12);
    });

    it('uses 8-row grid', () => {
      const layout = getDefaultLayout();
      expect(layout.rows).toBe(8);
    });

    it('all default widgets are visible', () => {
      const layout = getDefaultLayout();
      expect(layout.widgets.every((w) => w.visible)).toBe(true);
    });
  });

  describe('validateLayoutConfig', () => {
    it('returns true for valid config', () => {
      expect(validateLayoutConfig(VALID_CONFIG)).toBe(true);
    });

    it('returns false for null', () => {
      expect(validateLayoutConfig(null)).toBe(false);
    });

    it('returns false for non-object', () => {
      expect(validateLayoutConfig('string')).toBe(false);
      expect(validateLayoutConfig(42)).toBe(false);
    });

    it('returns false for missing grid', () => {
      expect(validateLayoutConfig({ widgets: [] })).toBe(false);
    });

    it('returns false for non-integer grid dimensions', () => {
      expect(
        validateLayoutConfig({
          grid: { columns: 12.5, rows: 8 },
          widgets: [{ widget_id: 'x', row: 0, col: 0, width: 1, height: 1, visible: true }],
        })
      ).toBe(false);
    });

    it('returns false when widget height exceeds grid rows', () => {
      expect(
        validateLayoutConfig({
          grid: { columns: 12, rows: 4 },
          widgets: [{ widget_id: 'x', row: 0, col: 0, width: 3, height: 5, visible: true }],
        })
      ).toBe(false);
    });
  });
});
