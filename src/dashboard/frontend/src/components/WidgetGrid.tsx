/**
 * WidgetGrid — renders widgets based on layout.json configuration.
 *
 * Reads the layout config, resolves each widget from the registry,
 * and renders them in a CSS grid wrapped in ErrorBoundaries.
 *
 * Validates: Requirements 13.1, 13.2, 13.3, 13.4, 13.5, 14.1, 14.2, 14.3, 14.4, 14.5, 12.7
 */

import { useMemo, useCallback } from 'react';
import { computeLayout, type ComputedWidgetPosition } from '../services/layout-engine';
import { getWidget } from '../services/registry';
import { ErrorBoundary } from './ErrorBoundary';
import { useTheme } from '../theme';
import layoutConfig from '../config/layout.json';

/**
 * WidgetGrid renders all visible widgets from the layout configuration.
 * Each widget is:
 * - Resolved from the widget registry by widget_id
 * - Positioned using CSS grid based on computed layout
 * - Wrapped in an ErrorBoundary for fault isolation
 */
export function WidgetGrid() {
  const theme = useTheme();

  const layout = useMemo(() => computeLayout(layoutConfig), []);

  const handleWidgetError = useCallback((widgetName: string) => {
    return (error: Error) => {
      console.error(`[WidgetGrid] Widget "${widgetName}" error:`, error.message);
    };
  }, []);

  const gridStyle: React.CSSProperties = {
    display: 'grid',
    gridTemplateColumns: `repeat(${layout.columns}, 1fr)`,
    gridTemplateRows: `repeat(${layout.rows}, 1fr)`,
    gap: theme.spacing.sm,
    width: '100%',
    height: '100%',
    padding: theme.spacing.sm,
    boxSizing: 'border-box',
  };

  return (
    <div style={gridStyle}>
      {layout.widgets
        .filter((pos: ComputedWidgetPosition) => pos.visible)
        .map((pos: ComputedWidgetPosition) => {
          const registration = getWidget(pos.widget_id);

          if (!registration) {
            // Widget not found in registry — render placeholder
            return (
              <div
                key={pos.widget_id}
                style={{
                  gridColumn: pos.gridColumn,
                  gridRow: pos.gridRow,
                  backgroundColor: theme.colors.surface,
                  borderRadius: theme.borderRadius.md,
                  border: `1px solid ${theme.colors.border}`,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: theme.colors.text.secondary,
                  fontFamily: theme.fonts.sans,
                  fontSize: theme.fontSize.sm,
                }}
              >
                Widget "{pos.widget_id}" not registered
              </div>
            );
          }

          const WidgetComponent = registration.component;

          return (
            <div
              key={pos.widget_id}
              style={{
                gridColumn: pos.gridColumn,
                gridRow: pos.gridRow,
                minWidth: 0,
                minHeight: 0,
                overflow: 'hidden',
              }}
            >
              <ErrorBoundary
                widgetName={registration.name}
                onError={handleWidgetError(registration.name)}
              >
                <WidgetComponent
                  dataSource={pos.widget_id}
                  width={0}
                  height={0}
                  onError={handleWidgetError(registration.name)}
                />
              </ErrorBoundary>
            </div>
          );
        })}
    </div>
  );
}
