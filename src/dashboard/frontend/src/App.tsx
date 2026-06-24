import { useEffect, useState, useCallback } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { ThemeProvider, useTheme } from './theme';
import { Sidebar } from './components/Sidebar';
import { ErrorBoundary } from './components/ErrorBoundary';
import { computeLayout, type ComputedLayout, type ComputedWidgetPosition } from './services/layout-engine';
import { getWidget } from './services/registry';
import { wsManager, type ConnectionStatus } from './services/websocket';
import layoutConfig from './config/layout.json';
import type { WidgetProps } from './types';

// Import and register widgets
import './widgets/register';

/**
 * Connection Status Banner component.
 * Shows a banner when WebSocket is disconnected or reconnecting.
 *
 * Requirements: 17.4, 17.5
 */
function ConnectionStatusBanner() {
  const theme = useTheme();
  const [status, setStatus] = useState<ConnectionStatus>(wsManager.getStatus());

  useEffect(() => {
    const unsubscribe = wsManager.onStatusChange((newStatus) => {
      setStatus(newStatus);
    });
    return unsubscribe;
  }, []);

  if (status === 'connected') {
    return null;
  }

  const isReconnecting = status === 'reconnecting';
  const bannerColor = isReconnecting ? theme.colors.warning : theme.colors.loss;
  const message = isReconnecting
    ? '⟳ Reconnecting to server...'
    : '⚠ Disconnected from server';

  return (
    <div
      role="alert"
      aria-live="polite"
      style={{
        width: '100%',
        padding: `${theme.spacing.xs} ${theme.spacing.md}`,
        backgroundColor: bannerColor,
        color: '#ffffff',
        fontFamily: theme.fonts.sans,
        fontSize: theme.fontSize.sm,
        textAlign: 'center',
        fontWeight: 600,
        zIndex: 1000,
      }}
    >
      {message}
    </div>
  );
}

/**
 * WidgetGrid renders widgets based on the computed layout.
 * Each widget is wrapped in an ErrorBoundary for isolation.
 *
 * Requirements: 14.1, 14.2, 14.3, 13.5
 */
function WidgetGrid({ layout }: { layout: ComputedLayout }) {
  const theme = useTheme();

  const handleWidgetError = useCallback((error: Error) => {
    console.error('[WidgetGrid] Widget error:', error.message);
  }, []);

  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: `repeat(${layout.columns}, 1fr)`,
        gridTemplateRows: `repeat(${layout.rows}, 1fr)`,
        gap: theme.spacing.sm,
        padding: theme.spacing.sm,
        width: '100%',
        height: '100%',
        boxSizing: 'border-box',
      }}
    >
      {layout.widgets
        .filter((w: ComputedWidgetPosition) => w.visible)
        .map((placement: ComputedWidgetPosition) => {
          const registration = getWidget(placement.widget_id);
          if (!registration) {
            return null;
          }

          const WidgetComponent = registration.component;
          const widgetProps: WidgetProps = {
            dataSource: placement.widget_id,
            width: 0, // Will be determined by CSS grid
            height: 0,
            onError: handleWidgetError,
          };

          return (
            <div
              key={placement.widget_id}
              style={{
                gridColumn: placement.gridColumn,
                gridRow: placement.gridRow,
                minWidth: 0,
                minHeight: 0,
                overflow: 'hidden',
              }}
            >
              <ErrorBoundary
                widgetName={placement.widget_id}
                onError={handleWidgetError}
              >
                <WidgetComponent {...widgetProps} />
              </ErrorBoundary>
            </div>
          );
        })}
    </div>
  );
}

/**
 * Overview view — shows the main dashboard with all widgets in grid layout.
 */
function OverviewView() {
  const [layout] = useState<ComputedLayout>(() => computeLayout(layoutConfig));

  return <WidgetGrid layout={layout} />;
}

/**
 * Bots view — shows the Bot Status Panel full-width.
 */
function BotsView() {
  const handleError = useCallback((error: Error) => {
    console.error('[BotsView] Widget error:', error.message);
  }, []);

  const registration = getWidget('bot_status_panel');
  if (!registration) {
    return <ViewPlaceholder title="Bots" />;
  }

  const WidgetComponent = registration.component;
  return (
    <div style={{ padding: '16px', height: '100%', boxSizing: 'border-box' }}>
      <ErrorBoundary widgetName="bot_status_panel" onError={handleError}>
        <WidgetComponent dataSource="bot_status_panel" width={0} height={0} onError={handleError} />
      </ErrorBoundary>
    </div>
  );
}

/**
 * Trades view — shows the Trade Table full-width.
 */
function TradesView() {
  const handleError = useCallback((error: Error) => {
    console.error('[TradesView] Widget error:', error.message);
  }, []);

  const registration = getWidget('trade_table');
  if (!registration) {
    return <ViewPlaceholder title="Trades" />;
  }

  const WidgetComponent = registration.component;
  return (
    <div style={{ padding: '16px', height: '100%', boxSizing: 'border-box' }}>
      <ErrorBoundary widgetName="trade_table" onError={handleError}>
        <WidgetComponent dataSource="trade_table" width={0} height={0} onError={handleError} />
      </ErrorBoundary>
    </div>
  );
}

/**
 * Alerts view — shows the Alert History Panel full-width.
 */
function AlertsView() {
  const handleError = useCallback((error: Error) => {
    console.error('[AlertsView] Widget error:', error.message);
  }, []);

  const registration = getWidget('alert_history_panel');
  if (!registration) {
    return <ViewPlaceholder title="Alerts" />;
  }

  const WidgetComponent = registration.component;
  return (
    <div style={{ padding: '16px', height: '100%', boxSizing: 'border-box' }}>
      <ErrorBoundary widgetName="alert_history_panel" onError={handleError}>
        <WidgetComponent dataSource="alert_history_panel" width={0} height={0} onError={handleError} />
      </ErrorBoundary>
    </div>
  );
}

// Settings view is imported from views/SettingsView.tsx
import { SettingsView } from './views/SettingsView';

/**
 * Placeholder component for views that are not yet fully implemented.
 */
function ViewPlaceholder({ title }: { title: string }) {
  const theme = useTheme();
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        height: '100%',
        fontFamily: theme.fonts.sans,
        fontSize: theme.fontSize.xl,
        color: theme.colors.text.secondary,
      }}
    >
      {title}
    </div>
  );
}

/**
 * Main dashboard layout with Sidebar and routed main content.
 */
function DashboardLayout() {
  const theme = useTheme();

  // Connect WebSocket on mount
  useEffect(() => {
    wsManager.connect();
    return () => {
      wsManager.disconnect();
    };
  }, []);

  return (
    <div
      style={{
        display: 'flex',
        height: '100vh',
        width: '100vw',
        overflow: 'hidden',
        backgroundColor: theme.colors.background,
      }}
    >
      <Sidebar />
      <div
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          minWidth: 0,
        }}
      >
        <ConnectionStatusBanner />
        <main
          style={{
            flex: 1,
            overflow: 'auto',
            minHeight: 0,
          }}
        >
          <Routes>
            <Route path="/" element={<OverviewView />} />
            <Route path="/bots" element={<BotsView />} />
            <Route path="/trades" element={<TradesView />} />
            <Route path="/alerts" element={<AlertsView />} />
            <Route path="/settings" element={<SettingsView />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

/**
 * App Shell — root component that integrates:
 * - BrowserRouter for client-side routing
 * - ThemeProvider for Dark Pro theme
 * - DashboardLayout with Sidebar and routed views
 * - Connection status banner
 * - ErrorBoundaries around widgets
 * - WidgetGrid driven by layout.json
 *
 * Requirements: 14.1, 14.2, 14.3, 14.5, 15.3, 17.4, 17.5
 */
function App() {
  return (
    <ThemeProvider>
      <BrowserRouter>
        <DashboardLayout />
      </BrowserRouter>
    </ThemeProvider>
  );
}

export default App;
