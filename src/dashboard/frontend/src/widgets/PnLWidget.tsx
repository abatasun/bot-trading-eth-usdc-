import { useEffect, useState, useCallback } from 'react';
import { useTheme } from '../theme';
import { api } from '../services/api';
import type { WidgetProps, PnLResponse, DailyPnL } from '../types';

/**
 * PnLWidget displays daily P/L (last 7 days) and weekly P/L summary.
 *
 * - Weekly summary card at top (pnl_usd, equity_start → equity_end, date range)
 * - Daily P/L list below (date, pnl_usd, equity change)
 * - Green for profit, red for loss
 * - Handles data_available: false gracefully
 * - Refreshes on mount and every 60 seconds
 *
 * Validates: Requirements 6.1, 6.8
 */
export const PnLWidget: React.FC<WidgetProps> = ({ onError }) => {
  const theme = useTheme();
  const [data, setData] = useState<PnLResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchData = useCallback(async () => {
    try {
      const response = await api.getPnL(7);
      setData(response);
    } catch (err) {
      onError(err instanceof Error ? err : new Error('Failed to fetch P/L data'));
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    fetchData();
    const interval = setInterval(fetchData, 60_000);
    return () => clearInterval(interval);
  }, [fetchData]);

  const formatUsd = (value: number): string => {
    const prefix = value >= 0 ? '+' : '-';
    return `${prefix}$${Math.abs(value).toFixed(2)}`;
  };

  const getPnlColor = (value: number): string => {
    if (value > 0) return theme.colors.profit;
    if (value < 0) return theme.colors.loss;
    return theme.colors.text.secondary;
  };

  if (loading) {
    return (
      <div style={styles.container(theme)}>
        <div style={styles.header(theme)}>P/L Summary</div>
        <div style={styles.loadingText(theme)}>Loading...</div>
      </div>
    );
  }

  if (!data || !data.data_available) {
    return (
      <div style={styles.container(theme)}>
        <div style={styles.header(theme)}>P/L Summary</div>
        <div style={styles.noDataMessage(theme)}>No trade data available</div>
      </div>
    );
  }

  const { weekly_pnl, daily_pnl } = data;

  return (
    <div style={styles.container(theme)}>
      <div style={styles.header(theme)}>P/L Summary</div>

      {/* Weekly Summary Card */}
      <div style={styles.weeklyCard(theme)}>
        <div style={styles.weeklyLabel(theme)}>
          Weekly ({weekly_pnl.start_date} → {weekly_pnl.end_date})
        </div>
        <div
          style={{
            ...styles.weeklyPnl(theme),
            color: getPnlColor(weekly_pnl.pnl_usd),
          }}
        >
          {formatUsd(weekly_pnl.pnl_usd)}
        </div>
        <div style={styles.equityRow(theme)}>
          <span style={styles.equityLabel(theme)}>Equity:</span>
          <span style={styles.equityValue(theme)}>
            ${weekly_pnl.equity_start.toFixed(2)} → ${weekly_pnl.equity_end.toFixed(2)}
          </span>
        </div>
      </div>

      {/* Daily P/L List */}
      <div style={styles.dailyList}>
        {daily_pnl.map((day: DailyPnL) => (
          <div key={day.date} style={styles.dailyRow(theme)}>
            <span style={styles.dailyDate(theme)}>{day.date}</span>
            <span
              style={{
                ...styles.dailyPnl(theme),
                color: getPnlColor(day.pnl_usd),
              }}
            >
              {formatUsd(day.pnl_usd)}
            </span>
            <span style={styles.dailyEquity(theme)}>
              ${day.equity_start.toFixed(2)} → ${day.equity_end.toFixed(2)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
};

// --- Styles ---

type ThemeType = ReturnType<typeof useTheme>;

const styles = {
  container: (t: ThemeType): React.CSSProperties => ({
    backgroundColor: t.colors.surface,
    borderRadius: t.borderRadius.md,
    border: `1px solid ${t.colors.border}`,
    padding: t.spacing.md,
    height: '100%',
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
  }),

  header: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.md,
    color: t.colors.text.primary,
    fontWeight: 600,
    marginBottom: t.spacing.sm,
  }),

  loadingText: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.sm,
    color: t.colors.text.secondary,
    textAlign: 'center',
    padding: t.spacing.lg,
  }),

  noDataMessage: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.sm,
    color: t.colors.text.secondary,
    textAlign: 'center',
    padding: t.spacing.lg,
  }),

  weeklyCard: (t: ThemeType): React.CSSProperties => ({
    backgroundColor: t.colors.background,
    borderRadius: t.borderRadius.sm,
    padding: t.spacing.sm,
    marginBottom: t.spacing.sm,
    border: `1px solid ${t.colors.border}`,
  }),

  weeklyLabel: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.xs,
    color: t.colors.text.secondary,
    marginBottom: t.spacing.xs,
  }),

  weeklyPnl: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.lg,
    fontWeight: 700,
    marginBottom: t.spacing.xs,
    color: t.colors.text.primary,
  }),

  equityRow: (t: ThemeType): React.CSSProperties => ({
    display: 'flex',
    alignItems: 'center',
    gap: t.spacing.xs,
  }),

  equityLabel: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.xs,
    color: t.colors.text.secondary,
  }),

  equityValue: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.xs,
    color: t.colors.text.primary,
  }),

  dailyList: {
    flex: 1,
    overflowY: 'auto' as const,
  },

  dailyRow: (t: ThemeType): React.CSSProperties => ({
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: `${t.spacing.xs} 0`,
    borderBottom: `1px solid ${t.colors.border}`,
  }),

  dailyDate: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.xs,
    color: t.colors.text.secondary,
    minWidth: '80px',
  }),

  dailyPnl: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.sm,
    fontWeight: 600,
    minWidth: '80px',
    textAlign: 'right',
    color: t.colors.text.primary,
  }),

  dailyEquity: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.xs,
    color: t.colors.text.secondary,
    textAlign: 'right',
  }),
};

export default PnLWidget;
