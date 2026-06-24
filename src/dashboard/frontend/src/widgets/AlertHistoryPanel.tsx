import { useEffect, useState, useCallback } from 'react';
import { useTheme } from '../theme';
import { api } from '../services/api';
import type { Alert, AlertType, AlertSeverity, WidgetProps } from '../types';

const PAGE_SIZE = 20;

const ALERT_TYPES: { value: AlertType | ''; label: string }[] = [
  { value: '', label: 'All Types' },
  { value: 'bottom_detected', label: 'Bottom Detected' },
  { value: 'macro_bottom', label: 'Macro Bottom' },
  { value: 'rsi_divergence', label: 'RSI Divergence' },
];

/**
 * AlertHistoryPanel widget displays alert history with type filtering
 * and severity color-coding.
 *
 * Columns: Timestamp, Type, Asset, Message, Severity.
 * Supports type filter dropdown.
 * Color-codes severity: info (blue), warning (amber), critical (red).
 *
 * Requirements: 8.1, 8.3, 8.4, 8.5
 */
export const AlertHistoryPanel: React.FC<WidgetProps> = ({ onError }) => {
  const theme = useTheme();
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [loading, setLoading] = useState(true);
  const [typeFilter, setTypeFilter] = useState<string>('');
  const [page, setPage] = useState(0);

  const fetchAlerts = useCallback(async () => {
    try {
      setLoading(true);
      const type = typeFilter || undefined;
      const data = await api.getAlerts(200, type);
      setAlerts(data);
      setPage(0);
    } catch (err) {
      onError(err instanceof Error ? err : new Error('Failed to fetch alerts'));
    } finally {
      setLoading(false);
    }
  }, [typeFilter, onError]);

  useEffect(() => {
    fetchAlerts();
  }, [fetchAlerts]);

  // Pagination
  const totalPages = Math.max(1, Math.ceil(alerts.length / PAGE_SIZE));
  const pagedAlerts = alerts.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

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

  const formatType = (type: AlertType): string => {
    switch (type) {
      case 'bottom_detected':
        return 'Bottom Detected';
      case 'macro_bottom':
        return 'Macro Bottom';
      case 'rsi_divergence':
        return 'RSI Divergence';
      default:
        return type;
    }
  };

  const getSeverityColor = (severity: AlertSeverity): string => {
    switch (severity) {
      case 'info':
        return theme.colors.info;
      case 'warning':
        return theme.colors.warning;
      case 'critical':
        return theme.colors.loss;
    }
  };

  const getSeverityLabel = (severity: AlertSeverity): string => {
    switch (severity) {
      case 'info':
        return 'INFO';
      case 'warning':
        return 'WARN';
      case 'critical':
        return 'CRIT';
    }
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
    tdMessage: {
      padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
      borderBottom: `1px solid ${theme.colors.border}`,
      color: theme.colors.text.primary,
      whiteSpace: 'normal' as const,
      maxWidth: '300px',
      overflow: 'hidden' as const,
      textOverflow: 'ellipsis' as const,
    },
    mono: {
      fontFamily: theme.fonts.mono,
    },
    severityBadge: (severity: AlertSeverity) => ({
      display: 'inline-block' as const,
      padding: '2px 8px',
      borderRadius: theme.borderRadius.sm,
      fontSize: theme.fontSize.xs,
      fontWeight: 600,
      fontFamily: theme.fonts.mono,
      color: getSeverityColor(severity),
      backgroundColor: `${getSeverityColor(severity)}20`,
    }),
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
        <h3 style={styles.title}>Alert History</h3>
        <select
          style={styles.select}
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          aria-label="Filter by alert type"
        >
          {ALERT_TYPES.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      </div>

      <div style={styles.tableWrapper}>
        {loading ? (
          <p style={styles.loading}>Loading alerts...</p>
        ) : alerts.length === 0 ? (
          <p style={styles.empty}>No alerts found.</p>
        ) : (
          <table style={styles.table}>
            <thead>
              <tr>
                <th style={styles.th}>Timestamp</th>
                <th style={styles.th}>Type</th>
                <th style={styles.th}>Asset</th>
                <th style={styles.th}>Message</th>
                <th style={styles.th}>Severity</th>
              </tr>
            </thead>
            <tbody>
              {pagedAlerts.map((alert, idx) => (
                <tr key={`${alert.timestamp}-${idx}`}>
                  <td style={{ ...styles.td, ...styles.mono }}>
                    {formatTimestamp(alert.timestamp)}
                  </td>
                  <td style={styles.td}>{formatType(alert.type)}</td>
                  <td style={{ ...styles.td, ...styles.mono }}>
                    {alert.asset}
                  </td>
                  <td style={styles.tdMessage} title={alert.message}>
                    {alert.message}
                  </td>
                  <td style={styles.td}>
                    <span style={styles.severityBadge(alert.severity)}>
                      {getSeverityLabel(alert.severity)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {!loading && alerts.length > 0 && (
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
