import { useEffect, useState, useCallback } from 'react';
import { useTheme } from '../theme';
import { api } from '../services/api';
import type { Trade, WidgetProps } from '../types';

const PAGE_SIZE = 20;

/**
 * TradeTable widget displays trade history in a paginated table.
 * Columns: Timestamp, Bot, Action, Price, Amount, Total Value.
 * Supports bot filter dropdown and color-codes buy (green) / sell (red) actions.
 *
 * Requirements: 7.1, 7.3, 7.4, 7.6
 */
export const TradeTable: React.FC<WidgetProps> = ({ onError }) => {
  const theme = useTheme();
  const [trades, setTrades] = useState<Trade[]>([]);
  const [loading, setLoading] = useState(true);
  const [botFilter, setBotFilter] = useState<string>('');
  const [page, setPage] = useState(0);

  const fetchTrades = useCallback(async () => {
    try {
      setLoading(true);
      const bot = botFilter || undefined;
      const data = await api.getTrades(500, bot);
      setTrades(data);
      setPage(0);
    } catch (err) {
      onError(err instanceof Error ? err : new Error('Failed to fetch trades'));
    } finally {
      setLoading(false);
    }
  }, [botFilter, onError]);

  useEffect(() => {
    fetchTrades();
  }, [fetchTrades]);

  // Derive unique bot names from data for filter dropdown
  const botNames = Array.from(new Set(trades.map((t) => t.bot_name))).sort();

  // Pagination
  const totalPages = Math.max(1, Math.ceil(trades.length / PAGE_SIZE));
  const pagedTrades = trades.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

  const formatTimestamp = (iso: string): string => {
    const d = new Date(iso);
    return d.toLocaleString('en-GB', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    });
  };

  const styles = {
    container: {
      backgroundColor: theme.colors.surface,
      borderRadius: theme.borderRadius.md,
      border: `1px solid ${theme.colors.border}`,
      padding: theme.spacing.md,
      height: '100%',
      display: 'flex' as const,
      flexDirection: 'column' as const,
      overflow: 'hidden',
      fontFamily: theme.fonts.sans,
    },
    header: {
      display: 'flex' as const,
      justifyContent: 'space-between' as const,
      alignItems: 'center' as const,
      marginBottom: theme.spacing.sm,
    },
    title: {
      fontSize: theme.fontSize.lg,
      fontWeight: 600,
      color: theme.colors.text.primary,
      margin: 0,
    },
    select: {
      backgroundColor: theme.colors.background,
      color: theme.colors.text.primary,
      border: `1px solid ${theme.colors.border}`,
      borderRadius: theme.borderRadius.sm,
      padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
      fontSize: theme.fontSize.sm,
      fontFamily: theme.fonts.sans,
      cursor: 'pointer',
    },
    tableWrapper: {
      flex: 1,
      overflow: 'auto' as const,
    },
    table: {
      width: '100%',
      borderCollapse: 'collapse' as const,
      fontSize: theme.fontSize.sm,
    },
    th: {
      textAlign: 'left' as const,
      padding: `${theme.spacing.sm} ${theme.spacing.sm}`,
      color: theme.colors.text.secondary,
      borderBottom: `1px solid ${theme.colors.border}`,
      fontWeight: 500,
      whiteSpace: 'nowrap' as const,
    },
    td: {
      padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
      borderBottom: `1px solid ${theme.colors.border}`,
      color: theme.colors.text.primary,
      whiteSpace: 'nowrap' as const,
    },
    mono: {
      fontFamily: theme.fonts.mono,
    },
    buy: {
      color: theme.colors.profit,
      fontWeight: 600,
    },
    sell: {
      color: theme.colors.loss,
      fontWeight: 600,
    },
    pagination: {
      display: 'flex' as const,
      justifyContent: 'space-between' as const,
      alignItems: 'center' as const,
      marginTop: theme.spacing.sm,
      paddingTop: theme.spacing.sm,
      borderTop: `1px solid ${theme.colors.border}`,
    },
    pageInfo: {
      color: theme.colors.text.secondary,
      fontSize: theme.fontSize.sm,
    },
    pageButton: {
      backgroundColor: theme.colors.background,
      color: theme.colors.text.primary,
      border: `1px solid ${theme.colors.border}`,
      borderRadius: theme.borderRadius.sm,
      padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
      fontSize: theme.fontSize.sm,
      cursor: 'pointer',
      fontFamily: theme.fonts.sans,
    },
    pageButtonDisabled: {
      opacity: 0.4,
      cursor: 'not-allowed',
    },
    loading: {
      color: theme.colors.text.secondary,
      textAlign: 'center' as const,
      padding: theme.spacing.lg,
    },
    empty: {
      color: theme.colors.text.secondary,
      textAlign: 'center' as const,
      padding: theme.spacing.lg,
    },
  };

  return (
    <div style={styles.container}>
      <div style={styles.header}>
        <h3 style={styles.title}>Trade History</h3>
        <select
          style={styles.select}
          value={botFilter}
          onChange={(e) => setBotFilter(e.target.value)}
          aria-label="Filter by bot"
        >
          <option value="">All Bots</option>
          {botNames.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>

      <div style={styles.tableWrapper}>
        {loading ? (
          <p style={styles.loading}>Loading trades...</p>
        ) : trades.length === 0 ? (
          <p style={styles.empty}>No trades found.</p>
        ) : (
          <table style={styles.table}>
            <thead>
              <tr>
                <th style={styles.th}>Timestamp</th>
                <th style={styles.th}>Bot</th>
                <th style={styles.th}>Action</th>
                <th style={styles.th}>Price</th>
                <th style={styles.th}>Amount</th>
                <th style={styles.th}>Total Value</th>
              </tr>
            </thead>
            <tbody>
              {pagedTrades.map((trade, idx) => (
                <tr key={`${trade.timestamp}-${idx}`}>
                  <td style={{ ...styles.td, ...styles.mono }}>
                    {formatTimestamp(trade.timestamp)}
                  </td>
                  <td style={styles.td}>{trade.bot_name}</td>
                  <td
                    style={{
                      ...styles.td,
                      ...(trade.action === 'buy' ? styles.buy : styles.sell),
                    }}
                  >
                    {trade.action.toUpperCase()}
                  </td>
                  <td style={{ ...styles.td, ...styles.mono }}>
                    {trade.price.toFixed(2)}
                  </td>
                  <td style={{ ...styles.td, ...styles.mono }}>
                    {trade.amount.toFixed(6)}
                  </td>
                  <td style={{ ...styles.td, ...styles.mono }}>
                    {trade.total_value.toFixed(2)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {!loading && trades.length > 0 && (
        <div style={styles.pagination}>
          <button
            style={{
              ...styles.pageButton,
              ...(page === 0 ? styles.pageButtonDisabled : {}),
            }}
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={page === 0}
            aria-label="Previous page"
          >
            ← Prev
          </button>
          <span style={styles.pageInfo}>
            Page {page + 1} of {totalPages}
          </span>
          <button
            style={{
              ...styles.pageButton,
              ...(page >= totalPages - 1 ? styles.pageButtonDisabled : {}),
            }}
            onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
            disabled={page >= totalPages - 1}
            aria-label="Next page"
          >
            Next →
          </button>
        </div>
      )}
    </div>
  );
};
