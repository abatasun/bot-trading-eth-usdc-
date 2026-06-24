/**
 * Bot Status Panel Widget
 *
 * Displays all 6 bots with their status, uptime, last activity, and mode.
 * Provides start/stop controls with confirmation dialog.
 * Receives real-time status updates via WebSocket /ws/bots.
 *
 * Requirements: 4.1, 4.4, 5.1, 5.2, 5.5, 5.6
 */

import { useState, useEffect, useCallback, useRef } from 'react';
import type { WidgetProps, BotInfo, WSMessage } from '../types';
import { useTheme } from '../theme';
import { api } from '../services/api';
import { wsManager } from '../services/websocket';

/** Format uptime_seconds into "Xh Ym" */
function formatUptime(seconds: number): string {
  if (seconds <= 0) return '0m';
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (hours > 0) {
    return `${hours}h ${minutes}m`;
  }
  return `${minutes}m`;
}

/** Format last_activity timestamp into relative time like "2m ago" */
function formatLastActivity(epochSeconds: number | null): string {
  if (epochSeconds === null) return 'Never';
  const now = Math.floor(Date.now() / 1000);
  const diff = now - epochSeconds;
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

/** Status indicator dot color based on bot status */
function getStatusColor(status: BotInfo['status'], theme: ReturnType<typeof useTheme>): string {
  switch (status) {
    case 'running':
      return theme.colors.profit;
    case 'stopped':
      return theme.colors.loss;
    case 'unknown':
      return theme.colors.warning;
  }
}

/** Confirmation dialog for stop action */
interface ConfirmDialogProps {
  botName: string;
  onConfirm: () => void;
  onCancel: () => void;
}

function ConfirmDialog({ botName, onConfirm, onCancel }: ConfirmDialogProps) {
  const theme = useTheme();

  return (
    <div
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        backgroundColor: 'rgba(0, 0, 0, 0.7)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 1000,
      }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
    >
      <div
        style={{
          backgroundColor: theme.colors.surface,
          border: `1px solid ${theme.colors.border}`,
          borderRadius: theme.borderRadius.md,
          padding: theme.spacing.lg,
          maxWidth: '360px',
          width: '90%',
        }}
      >
        <h3
          id="confirm-dialog-title"
          style={{
            margin: `0 0 ${theme.spacing.md}`,
            fontFamily: theme.fonts.sans,
            fontSize: theme.fontSize.md,
            color: theme.colors.text.primary,
          }}
        >
          Stop Bot
        </h3>
        <p
          style={{
            margin: `0 0 ${theme.spacing.lg}`,
            fontFamily: theme.fonts.sans,
            fontSize: theme.fontSize.sm,
            color: theme.colors.text.secondary,
          }}
        >
          Are you sure you want to stop <strong>{botName}</strong>? This will terminate the bot process.
        </p>
        <div style={{ display: 'flex', gap: theme.spacing.sm, justifyContent: 'flex-end' }}>
          <button
            onClick={onCancel}
            style={{
              padding: `${theme.spacing.xs} ${theme.spacing.md}`,
              backgroundColor: 'transparent',
              border: `1px solid ${theme.colors.border}`,
              borderRadius: theme.borderRadius.sm,
              color: theme.colors.text.secondary,
              fontFamily: theme.fonts.sans,
              fontSize: theme.fontSize.sm,
              cursor: 'pointer',
            }}
          >
            Cancel
          </button>
          <button
            onClick={onConfirm}
            style={{
              padding: `${theme.spacing.xs} ${theme.spacing.md}`,
              backgroundColor: theme.colors.loss,
              border: 'none',
              borderRadius: theme.borderRadius.sm,
              color: theme.colors.text.primary,
              fontFamily: theme.fonts.sans,
              fontSize: theme.fontSize.sm,
              cursor: 'pointer',
            }}
          >
            Stop
          </button>
        </div>
      </div>
    </div>
  );
}

/** Individual bot card/row */
interface BotCardProps {
  bot: BotInfo;
  onStart: (botId: string) => void;
  onStop: (botId: string) => void;
  isActionPending: boolean;
}

function BotCard({ bot, onStart, onStop, isActionPending }: BotCardProps) {
  const theme = useTheme();
  const statusColor = getStatusColor(bot.status, theme);

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: `${theme.spacing.sm} ${theme.spacing.md}`,
        backgroundColor: theme.colors.surface,
        borderRadius: theme.borderRadius.sm,
        border: `1px solid ${theme.colors.border}`,
        marginBottom: theme.spacing.xs,
      }}
    >
      {/* Left section: status dot + name + mode */}
      <div style={{ display: 'flex', alignItems: 'center', gap: theme.spacing.sm, flex: 1, minWidth: 0 }}>
        {/* Status indicator dot */}
        <span
          style={{
            width: '8px',
            height: '8px',
            borderRadius: '50%',
            backgroundColor: statusColor,
            flexShrink: 0,
          }}
          title={bot.status}
          aria-label={`Status: ${bot.status}`}
        />

        {/* Bot name and mode */}
        <div style={{ minWidth: 0 }}>
          <div
            style={{
              fontFamily: theme.fonts.sans,
              fontSize: theme.fontSize.sm,
              color: theme.colors.text.primary,
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
            }}
          >
            {bot.name}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: theme.spacing.xs, marginTop: '2px' }}>
            {/* Mode badge */}
            <span
              style={{
                fontFamily: theme.fonts.mono,
                fontSize: theme.fontSize.xs,
                color: bot.mode === 'live' ? theme.colors.profit : theme.colors.text.secondary,
                backgroundColor: bot.mode === 'live'
                  ? `${theme.colors.profit}20`
                  : `${theme.colors.text.secondary}20`,
                padding: '1px 6px',
                borderRadius: theme.borderRadius.sm,
                textTransform: 'uppercase',
              }}
            >
              {bot.mode}
            </span>
          </div>
        </div>
      </div>

      {/* Middle section: uptime + last activity */}
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', marginRight: theme.spacing.sm }}>
        <span
          style={{
            fontFamily: theme.fonts.mono,
            fontSize: theme.fontSize.xs,
            color: theme.colors.text.secondary,
          }}
        >
          {bot.status === 'running' ? formatUptime(bot.uptime_seconds) : '—'}
        </span>
        <span
          style={{
            fontFamily: theme.fonts.mono,
            fontSize: theme.fontSize.xs,
            color: theme.colors.text.secondary,
            marginTop: '2px',
          }}
        >
          {formatLastActivity(bot.last_activity)}
        </span>
      </div>

      {/* Right section: action button + error tooltip */}
      <div style={{ display: 'flex', alignItems: 'center', gap: theme.spacing.xs }}>
        {/* Error reason tooltip for unknown status */}
        {bot.status === 'unknown' && bot.error_reason && (
          <span
            title={bot.error_reason}
            style={{
              fontFamily: theme.fonts.sans,
              fontSize: theme.fontSize.xs,
              color: theme.colors.warning,
              cursor: 'help',
            }}
            aria-label={`Error: ${bot.error_reason}`}
          >
            ⚠
          </span>
        )}

        {/* Start/Stop button */}
        {bot.status === 'running' ? (
          <button
            onClick={() => onStop(bot.bot_id)}
            disabled={isActionPending}
            aria-label={`Stop ${bot.name}`}
            style={{
              padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
              backgroundColor: 'transparent',
              border: `1px solid ${theme.colors.loss}`,
              borderRadius: theme.borderRadius.sm,
              color: theme.colors.loss,
              fontFamily: theme.fonts.sans,
              fontSize: theme.fontSize.xs,
              cursor: isActionPending ? 'not-allowed' : 'pointer',
              opacity: isActionPending ? 0.5 : 1,
            }}
          >
            Stop
          </button>
        ) : (
          <button
            onClick={() => onStart(bot.bot_id)}
            disabled={isActionPending || bot.status === 'unknown'}
            aria-label={`Start ${bot.name}`}
            style={{
              padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
              backgroundColor: 'transparent',
              border: `1px solid ${theme.colors.profit}`,
              borderRadius: theme.borderRadius.sm,
              color: theme.colors.profit,
              fontFamily: theme.fonts.sans,
              fontSize: theme.fontSize.xs,
              cursor: isActionPending || bot.status === 'unknown' ? 'not-allowed' : 'pointer',
              opacity: isActionPending || bot.status === 'unknown' ? 0.5 : 1,
            }}
          >
            Start
          </button>
        )}
      </div>
    </div>
  );
}

/**
 * BotStatusPanel widget component.
 *
 * Displays all 6 bots with real-time status updates via WebSocket.
 * Provides start/stop controls with confirmation dialog for stop actions.
 */
export function BotStatusPanel({ onError }: WidgetProps) {
  const theme = useTheme();
  const [bots, setBots] = useState<BotInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [pendingActions, setPendingActions] = useState<Set<string>>(new Set());
  const [confirmStop, setConfirmStop] = useState<BotInfo | null>(null);
  const mountedRef = useRef(true);

  // Fetch initial bot data
  useEffect(() => {
    mountedRef.current = true;

    async function fetchBots() {
      try {
        const data = await api.getBots();
        if (mountedRef.current) {
          setBots(data);
          setLoading(false);
        }
      } catch (err) {
        if (mountedRef.current) {
          setLoading(false);
          onError(err instanceof Error ? err : new Error('Failed to fetch bot statuses'));
        }
      }
    }

    fetchBots();

    return () => {
      mountedRef.current = false;
    };
  }, [onError]);

  // Subscribe to WebSocket bot_update messages
  useEffect(() => {
    const unsubscribe = wsManager.onMessage((message: WSMessage) => {
      if (message.type === 'bot_update') {
        setBots((prev) =>
          prev.map((bot) =>
            bot.bot_id === message.data.bot_id ? message.data : bot
          )
        );
      }
    });

    return unsubscribe;
  }, []);

  // Handle start bot
  const handleStart = useCallback(async (botId: string) => {
    setPendingActions((prev) => new Set(prev).add(botId));
    try {
      const updatedBot = await api.startBot(botId);
      if (mountedRef.current) {
        setBots((prev) =>
          prev.map((bot) => (bot.bot_id === botId ? updatedBot : bot))
        );
      }
    } catch (err) {
      if (mountedRef.current) {
        onError(err instanceof Error ? err : new Error(`Failed to start bot ${botId}`));
      }
    } finally {
      if (mountedRef.current) {
        setPendingActions((prev) => {
          const next = new Set(prev);
          next.delete(botId);
          return next;
        });
      }
    }
  }, [onError]);

  // Handle stop bot (with confirmation)
  const handleStopRequest = useCallback((botId: string) => {
    const bot = bots.find((b) => b.bot_id === botId);
    if (bot) {
      setConfirmStop(bot);
    }
  }, [bots]);

  const handleStopConfirm = useCallback(async () => {
    if (!confirmStop) return;
    const botId = confirmStop.bot_id;
    setConfirmStop(null);

    setPendingActions((prev) => new Set(prev).add(botId));
    try {
      const updatedBot = await api.stopBot(botId);
      if (mountedRef.current) {
        setBots((prev) =>
          prev.map((bot) => (bot.bot_id === botId ? updatedBot : bot))
        );
      }
    } catch (err) {
      if (mountedRef.current) {
        onError(err instanceof Error ? err : new Error(`Failed to stop bot ${botId}`));
      }
    } finally {
      if (mountedRef.current) {
        setPendingActions((prev) => {
          const next = new Set(prev);
          next.delete(botId);
          return next;
        });
      }
    }
  }, [confirmStop, onError]);

  const handleStopCancel = useCallback(() => {
    setConfirmStop(null);
  }, []);

  if (loading) {
    return (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          height: '100%',
          color: theme.colors.text.secondary,
          fontFamily: theme.fonts.sans,
          fontSize: theme.fontSize.sm,
        }}
      >
        Loading bots...
      </div>
    );
  }

  const runningCount = bots.filter((b) => b.status === 'running').length;

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        overflow: 'hidden',
      }}
    >
      {/* Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: `${theme.spacing.sm} ${theme.spacing.md}`,
          borderBottom: `1px solid ${theme.colors.border}`,
        }}
      >
        <span
          style={{
            fontFamily: theme.fonts.sans,
            fontSize: theme.fontSize.sm,
            color: theme.colors.text.primary,
            fontWeight: 600,
          }}
        >
          Bots
        </span>
        <span
          style={{
            fontFamily: theme.fonts.mono,
            fontSize: theme.fontSize.xs,
            color: theme.colors.text.secondary,
          }}
        >
          {runningCount}/{bots.length} running
        </span>
      </div>

      {/* Bot list */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: theme.spacing.sm,
        }}
      >
        {bots.map((bot) => (
          <BotCard
            key={bot.bot_id}
            bot={bot}
            onStart={handleStart}
            onStop={handleStopRequest}
            isActionPending={pendingActions.has(bot.bot_id)}
          />
        ))}
      </div>

      {/* Confirmation dialog */}
      {confirmStop && (
        <ConfirmDialog
          botName={confirmStop.name}
          onConfirm={handleStopConfirm}
          onCancel={handleStopCancel}
        />
      )}
    </div>
  );
}
