/**
 * WebSocket Manager service for the Trading Dashboard.
 *
 * Manages connections to /ws/price and /ws/bots endpoints with:
 * - Exponential backoff reconnection (1s base, 30s max)
 * - Connection status tracking (connected/disconnected/reconnecting)
 * - Stale-data detection after 30s disconnect
 * - Automatic data reload on reconnection
 *
 * Requirements: 17.3, 17.4, 17.5, 20.3, 20.6, 20.7
 */

import type { WSMessage, BotInfo, Candle } from '../types';

export type ConnectionStatus = 'connected' | 'disconnected' | 'reconnecting';

export interface StaleDataInfo {
  isStale: boolean;
  lastUpdateTimestamp: number | null;
}

export type MessageHandler = (message: WSMessage) => void;
export type StatusChangeHandler = (status: ConnectionStatus) => void;
export type StaleDataHandler = (info: StaleDataInfo) => void;
export type ReconnectHandler = () => void;

/** Base delay for exponential backoff in ms */
const BASE_DELAY_MS = 1000;
/** Maximum delay for exponential backoff in ms */
const MAX_DELAY_MS = 30000;
/** Time in ms after which data is considered stale */
const STALE_THRESHOLD_MS = 30000;

/**
 * Calculate exponential backoff delay with jitter.
 * delay = min(BASE_DELAY_MS * 2^attempt, MAX_DELAY_MS) + random jitter
 */
export function calculateBackoffDelay(attempt: number): number {
  const exponentialDelay = Math.min(BASE_DELAY_MS * Math.pow(2, attempt), MAX_DELAY_MS);
  const jitter = Math.random() * BASE_DELAY_MS * 0.5; // 0–500ms jitter
  return exponentialDelay + jitter;
}

/**
 * Manages a single WebSocket connection with reconnection logic.
 */
class WebSocketConnection {
  private ws: WebSocket | null = null;
  private url: string;
  private reconnectAttempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private status: ConnectionStatus = 'disconnected';
  private onMessage: ((data: unknown) => void) | null = null;
  private onStatusChange: ((status: ConnectionStatus) => void) | null = null;
  private closed = false;

  constructor(url: string) {
    this.url = url;
  }

  setOnMessage(handler: (data: unknown) => void): void {
    this.onMessage = handler;
  }

  setOnStatusChange(handler: (status: ConnectionStatus) => void): void {
    this.onStatusChange = handler;
  }

  getStatus(): ConnectionStatus {
    return this.status;
  }

  connect(): void {
    this.closed = false;
    this.createConnection();
  }

  disconnect(): void {
    this.closed = true;
    this.clearReconnectTimer();
    if (this.ws) {
      this.ws.onclose = null; // Prevent reconnect on intentional close
      this.ws.close();
      this.ws = null;
    }
    this.setStatus('disconnected');
  }

  private createConnection(): void {
    if (this.closed) return;

    try {
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const host = window.location.host;
      this.ws = new WebSocket(`${protocol}//${host}${this.url}`);

      this.ws.onopen = () => {
        this.reconnectAttempt = 0;
        this.setStatus('connected');
      };

      this.ws.onmessage = (event: MessageEvent) => {
        try {
          const data = JSON.parse(event.data);
          this.onMessage?.(data);
        } catch {
          // Ignore malformed messages
        }
      };

      this.ws.onclose = () => {
        if (!this.closed) {
          this.scheduleReconnect();
        }
      };

      this.ws.onerror = () => {
        // onerror is always followed by onclose, so reconnect is handled there
      };
    } catch {
      if (!this.closed) {
        this.scheduleReconnect();
      }
    }
  }

  private scheduleReconnect(): void {
    this.setStatus('reconnecting');
    this.clearReconnectTimer();

    const delay = calculateBackoffDelay(this.reconnectAttempt);
    this.reconnectAttempt++;

    this.reconnectTimer = setTimeout(() => {
      this.createConnection();
    }, delay);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private setStatus(newStatus: ConnectionStatus): void {
    if (this.status !== newStatus) {
      this.status = newStatus;
      this.onStatusChange?.(newStatus);
    }
  }
}

/**
 * WebSocket Manager that coordinates connections to /ws/price and /ws/bots.
 *
 * Provides an event-based API for consumers to subscribe to messages,
 * connection status changes, stale-data indicators, and reconnection events.
 */
export class WebSocketManager {
  private priceConnection: WebSocketConnection;
  private botsConnection: WebSocketConnection;

  private messageHandlers: Set<MessageHandler> = new Set();
  private statusChangeHandlers: Set<StatusChangeHandler> = new Set();
  private staleDataHandlers: Set<StaleDataHandler> = new Set();
  private reconnectHandlers: Set<ReconnectHandler> = new Set();

  private overallStatus: ConnectionStatus = 'disconnected';
  private lastUpdateTimestamp: number | null = null;
  private staleTimer: ReturnType<typeof setTimeout> | null = null;
  private isStale = false;
  // Written on disconnect/reconnect for potential future use (e.g., stale duration display)
  private disconnectedAt: number | null = null;

  constructor() {
    this.priceConnection = new WebSocketConnection('/ws/price');
    this.botsConnection = new WebSocketConnection('/ws/bots');

    this.priceConnection.setOnMessage((data) => this.handlePriceMessage(data));
    this.botsConnection.setOnMessage((data) => this.handleBotsMessage(data));

    this.priceConnection.setOnStatusChange((status) =>
      this.handleConnectionStatusChange('price', status)
    );
    this.botsConnection.setOnStatusChange((status) =>
      this.handleConnectionStatusChange('bots', status)
    );
  }

  /** Start both WebSocket connections */
  connect(): void {
    this.priceConnection.connect();
    this.botsConnection.connect();
  }

  /** Close both WebSocket connections */
  disconnect(): void {
    this.priceConnection.disconnect();
    this.botsConnection.disconnect();
    this.clearStaleTimer();
    this.updateOverallStatus();
  }

  /** Subscribe to incoming WebSocket messages */
  onMessage(handler: MessageHandler): () => void {
    this.messageHandlers.add(handler);
    return () => {
      this.messageHandlers.delete(handler);
    };
  }

  /** Subscribe to connection status changes */
  onStatusChange(handler: StatusChangeHandler): () => void {
    this.statusChangeHandlers.add(handler);
    return () => {
      this.statusChangeHandlers.delete(handler);
    };
  }

  /** Subscribe to stale-data indicator changes */
  onStaleData(handler: StaleDataHandler): () => void {
    this.staleDataHandlers.add(handler);
    return () => {
      this.staleDataHandlers.delete(handler);
    };
  }

  /** Subscribe to reconnection events (triggers data reload) */
  onReconnect(handler: ReconnectHandler): () => void {
    this.reconnectHandlers.add(handler);
    return () => {
      this.reconnectHandlers.delete(handler);
    };
  }

  /** Get current connection status */
  getStatus(): ConnectionStatus {
    return this.overallStatus;
  }

  /** Get stale data info */
  getStaleDataInfo(): StaleDataInfo {
    return {
      isStale: this.isStale,
      lastUpdateTimestamp: this.lastUpdateTimestamp,
    };
  }

  /** Get the last update timestamp */
  getLastUpdateTimestamp(): number | null {
    return this.lastUpdateTimestamp;
  }

  private handlePriceMessage(data: unknown): void {
    this.recordUpdate();

    if (isObject(data) && 'type' in data) {
      const msg = data as Record<string, unknown>;

      if (msg.type === 'candle' && isObject(msg.data)) {
        const message: WSMessage = {
          type: 'candle',
          data: msg.data as unknown as Candle,
        };
        this.emitMessage(message);
      } else if (msg.type === 'candles_init' && Array.isArray(msg.data)) {
        const message: WSMessage = {
          type: 'candles_init',
          data: msg.data as Candle[],
        };
        this.emitMessage(message);
      } else if (msg.type === 'status' && 'connected' in msg) {
        const message: WSMessage = {
          type: 'status',
          connected: msg.connected as boolean,
        };
        this.emitMessage(message);
      }
    }
  }

  private handleBotsMessage(data: unknown): void {
    this.recordUpdate();

    if (isObject(data) && 'type' in data) {
      const msg = data as Record<string, unknown>;

      if (msg.type === 'bot_update' && isObject(msg.data)) {
        const message: WSMessage = {
          type: 'bot_update',
          data: msg.data as unknown as BotInfo,
        };
        this.emitMessage(message);
      }
    }
  }

  private handleConnectionStatusChange(
    _source: 'price' | 'bots',
    _status: ConnectionStatus
  ): void {
    const previousOverall = this.overallStatus;
    this.updateOverallStatus();

    // Detect transition from disconnected/reconnecting to connected
    if (
      this.overallStatus === 'connected' &&
      previousOverall !== 'connected'
    ) {
      this.onReconnected();
    }

    // Detect transition to disconnected/reconnecting
    if (
      this.overallStatus !== 'connected' &&
      previousOverall === 'connected'
    ) {
      this.onDisconnected();
    }
  }

  private updateOverallStatus(): void {
    const priceStatus = this.priceConnection.getStatus();
    const botsStatus = this.botsConnection.getStatus();

    let newStatus: ConnectionStatus;

    if (priceStatus === 'connected' && botsStatus === 'connected') {
      newStatus = 'connected';
    } else if (priceStatus === 'disconnected' && botsStatus === 'disconnected') {
      newStatus = 'disconnected';
    } else {
      // At least one is reconnecting or one is connected while other isn't
      newStatus = 'reconnecting';
    }

    if (this.overallStatus !== newStatus) {
      this.overallStatus = newStatus;
      this.emitStatusChange(newStatus);
    }
  }

  private onReconnected(): void {
    // Clear stale indicators (Requirement 20.7)
    this.clearStaleTimer();
    this.disconnectedAt = null;

    if (this.isStale) {
      this.isStale = false;
      this.emitStaleData({
        isStale: false,
        lastUpdateTimestamp: this.lastUpdateTimestamp,
      });
    }

    // Trigger data reload for all active widgets (Requirement 20.7)
    for (const handler of this.reconnectHandlers) {
      handler();
    }
  }

  private onDisconnected(): void {
    this.disconnectedAt = Date.now();
    this.startStaleTimer();
  }

  private startStaleTimer(): void {
    this.clearStaleTimer();

    this.staleTimer = setTimeout(() => {
      // Mark data as stale after 30s disconnect (Requirement 20.6)
      this.isStale = true;
      this.emitStaleData({
        isStale: true,
        lastUpdateTimestamp: this.lastUpdateTimestamp ?? this.disconnectedAt,
      });
    }, STALE_THRESHOLD_MS);
  }

  private clearStaleTimer(): void {
    if (this.staleTimer !== null) {
      clearTimeout(this.staleTimer);
      this.staleTimer = null;
    }
  }

  private recordUpdate(): void {
    this.lastUpdateTimestamp = Date.now();
  }

  private emitMessage(message: WSMessage): void {
    for (const handler of this.messageHandlers) {
      handler(message);
    }
  }

  private emitStatusChange(status: ConnectionStatus): void {
    for (const handler of this.statusChangeHandlers) {
      handler(status);
    }
  }

  private emitStaleData(info: StaleDataInfo): void {
    for (const handler of this.staleDataHandlers) {
      handler(info);
    }
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Singleton WebSocket Manager instance */
export const wsManager = new WebSocketManager();
