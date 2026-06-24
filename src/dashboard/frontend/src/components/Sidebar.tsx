import { useEffect, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { useTheme } from '../theme';
import { api } from '../services/api';
import { wsManager } from '../services/websocket';
import type { BotInfo, PnLResponse, WSMessage } from '../types';

/**
 * Sidebar Navigation component.
 *
 * Fixed-width sidebar on the left side with:
 * - Navigation menu: Overview (default), Bots, Trades, Alerts, Settings
 * - Active item highlight
 * - Summary at bottom: running bot count, today's P/L
 * - Client-side navigation via React Router (no full page reload)
 *
 * Requirements: 15.1, 15.2, 15.3, 15.4, 15.5
 */

interface NavItem {
  label: string;
  path: string;
  icon: string;
}

const NAV_ITEMS: NavItem[] = [
  { label: 'Overview', path: '/', icon: '📊' },
  { label: 'Bots', path: '/bots', icon: '🤖' },
  { label: 'Trades', path: '/trades', icon: '💹' },
  { label: 'Alerts', path: '/alerts', icon: '🔔' },
  { label: 'Settings', path: '/settings', icon: '⚙️' },
];

const SIDEBAR_WIDTH = 220;

export function Sidebar() {
  const theme = useTheme();
  const location = useLocation();
  const [runningBots, setRunningBots] = useState<number>(0);
  const [todayPnL, setTodayPnL] = useState<number | null>(null);

  // Fetch initial bot statuses and P/L
  useEffect(() => {
    async function fetchSummary() {
      try {
        const bots: BotInfo[] = await api.getBots();
        setRunningBots(bots.filter((b) => b.status === 'running').length);
      } catch {
        // Silently handle - summary is non-critical
      }

      try {
        const pnl: PnLResponse = await api.getPnL(1);
        if (pnl.data_available && pnl.daily_pnl.length > 0) {
          setTodayPnL(pnl.daily_pnl[0].pnl_usd);
        }
      } catch {
        // Silently handle - summary is non-critical
      }
    }

    fetchSummary();
  }, []);

  // Subscribe to bot status updates via WebSocket
  useEffect(() => {
    const unsubscribe = wsManager.onMessage((message: WSMessage) => {
      if (message.type === 'bot_update') {
        // Re-fetch bot count on any bot status change
        api.getBots().then((bots) => {
          setRunningBots(bots.filter((b) => b.status === 'running').length);
        }).catch(() => {
          // Silently handle
        });
      }
    });

    return unsubscribe;
  }, []);

  const isActive = (path: string): boolean => {
    if (path === '/') {
      return location.pathname === '/';
    }
    return location.pathname.startsWith(path);
  };

  return (
    <nav
      style={{
        width: `${SIDEBAR_WIDTH}px`,
        minWidth: `${SIDEBAR_WIDTH}px`,
        height: '100vh',
        backgroundColor: theme.colors.surface,
        borderRight: `1px solid ${theme.colors.border}`,
        display: 'flex',
        flexDirection: 'column',
        fontFamily: theme.fonts.sans,
        position: 'sticky',
        top: 0,
      }}
      aria-label="Main navigation"
    >
      {/* Logo / Title */}
      <div
        style={{
          padding: theme.spacing.lg,
          borderBottom: `1px solid ${theme.colors.border}`,
        }}
      >
        <h1
          style={{
            margin: 0,
            fontSize: theme.fontSize.lg,
            fontFamily: theme.fonts.sans,
            color: theme.colors.text.primary,
            fontWeight: 600,
          }}
        >
          Trading Dashboard
        </h1>
      </div>

      {/* Navigation Items */}
      <ul
        style={{
          listStyle: 'none',
          margin: 0,
          padding: `${theme.spacing.sm} 0`,
          flex: 1,
        }}
      >
        {NAV_ITEMS.map((item) => (
          <li key={item.path}>
            <NavLink
              to={item.path}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: theme.spacing.sm,
                padding: `${theme.spacing.sm} ${theme.spacing.lg}`,
                textDecoration: 'none',
                fontSize: theme.fontSize.md,
                fontFamily: theme.fonts.sans,
                color: isActive(item.path)
                  ? theme.colors.text.primary
                  : theme.colors.text.secondary,
                backgroundColor: isActive(item.path)
                  ? theme.colors.surfaceHover
                  : 'transparent',
                borderLeft: isActive(item.path)
                  ? `3px solid ${theme.colors.profit}`
                  : '3px solid transparent',
                transition: 'background-color 0.15s, color 0.15s',
              }}
              onMouseEnter={(e) => {
                if (!isActive(item.path)) {
                  e.currentTarget.style.backgroundColor = theme.colors.surfaceHover;
                  e.currentTarget.style.color = theme.colors.text.primary;
                }
              }}
              onMouseLeave={(e) => {
                if (!isActive(item.path)) {
                  e.currentTarget.style.backgroundColor = 'transparent';
                  e.currentTarget.style.color = theme.colors.text.secondary;
                }
              }}
              aria-current={isActive(item.path) ? 'page' : undefined}
            >
              <span style={{ fontSize: theme.fontSize.lg }}>{item.icon}</span>
              <span>{item.label}</span>
            </NavLink>
          </li>
        ))}
      </ul>

      {/* Summary Footer */}
      <div
        style={{
          padding: theme.spacing.md,
          borderTop: `1px solid ${theme.colors.border}`,
          display: 'flex',
          flexDirection: 'column',
          gap: theme.spacing.xs,
        }}
      >
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            fontSize: theme.fontSize.sm,
            fontFamily: theme.fonts.sans,
          }}
        >
          <span style={{ color: theme.colors.text.secondary }}>Bots Running</span>
          <span
            style={{
              color: runningBots > 0 ? theme.colors.profit : theme.colors.text.secondary,
              fontFamily: theme.fonts.mono,
              fontWeight: 600,
            }}
          >
            {runningBots}
          </span>
        </div>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            fontSize: theme.fontSize.sm,
            fontFamily: theme.fonts.sans,
          }}
        >
          <span style={{ color: theme.colors.text.secondary }}>Today P/L</span>
          <span
            style={{
              color:
                todayPnL === null
                  ? theme.colors.text.secondary
                  : todayPnL >= 0
                    ? theme.colors.profit
                    : theme.colors.loss,
              fontFamily: theme.fonts.mono,
              fontWeight: 600,
            }}
          >
            {todayPnL === null
              ? '—'
              : `${todayPnL >= 0 ? '+' : ''}$${todayPnL.toFixed(2)}`}
          </span>
        </div>
      </div>
    </nav>
  );
}
