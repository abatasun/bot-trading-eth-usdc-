/**
 * @vitest-environment node
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  WebSocketManager,
  calculateBackoffDelay,
  type ConnectionStatus,
  type StaleDataInfo,
} from './websocket';
import type { WSMessage } from '../types';

// Mock WebSocket
class MockWebSocket {
  static instances: MockWebSocket[] = [];
  url: string;
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  readyState = 0; // CONNECTING

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  close() {
    this.readyState = 3; // CLOSED
  }

  simulateOpen() {
    this.readyState = 1; // OPEN
    this.onopen?.();
  }

  simulateMessage(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }

  simulateClose() {
    this.readyState = 3;
    this.onclose?.();
  }

  simulateError() {
    this.onerror?.();
  }
}

describe('calculateBackoffDelay', () => {
  it('returns base delay (1s) + jitter for attempt 0', () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);
    const delay = calculateBackoffDelay(0);
    expect(delay).toBe(1000); // 1000 * 2^0 = 1000, jitter = 0
    vi.restoreAllMocks();
  });

  it('doubles delay for each attempt', () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);
    expect(calculateBackoffDelay(0)).toBe(1000);
    expect(calculateBackoffDelay(1)).toBe(2000);
    expect(calculateBackoffDelay(2)).toBe(4000);
    expect(calculateBackoffDelay(3)).toBe(8000);
    expect(calculateBackoffDelay(4)).toBe(16000);
    vi.restoreAllMocks();
  });

  it('caps at 30s max delay', () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);
    expect(calculateBackoffDelay(5)).toBe(30000); // 1000 * 2^5 = 32000, capped at 30000
    expect(calculateBackoffDelay(10)).toBe(30000);
    expect(calculateBackoffDelay(100)).toBe(30000);
    vi.restoreAllMocks();
  });

  it('adds random jitter (0 to 500ms)', () => {
    vi.spyOn(Math, 'random').mockReturnValue(1);
    const delay = calculateBackoffDelay(0);
    expect(delay).toBe(1500); // 1000 + 500 jitter
    vi.restoreAllMocks();
  });
});

describe('WebSocketManager', () => {
  let manager: WebSocketManager;

  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.instances = [];
    // Mock window.location for WebSocket URL construction
    vi.stubGlobal('window', {
      location: { protocol: 'http:', host: 'localhost:3000' },
    });
    vi.stubGlobal('WebSocket', MockWebSocket);
    manager = new WebSocketManager();
  });

  afterEach(() => {
    manager.disconnect();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  describe('connection management', () => {
    it('creates connections to /ws/price and /ws/bots on connect()', () => {
      manager.connect();
      expect(MockWebSocket.instances).toHaveLength(2);
      expect(MockWebSocket.instances[0].url).toContain('/ws/price');
      expect(MockWebSocket.instances[1].url).toContain('/ws/bots');
    });

    it('reports connected when both connections are open', () => {
      const statusChanges: ConnectionStatus[] = [];
      manager.onStatusChange((s) => statusChanges.push(s));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      expect(manager.getStatus()).toBe('connected');
      expect(statusChanges).toContain('connected');
    });

    it('reports reconnecting when one connection drops', () => {
      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      MockWebSocket.instances[0].simulateClose();

      expect(manager.getStatus()).toBe('reconnecting');
    });

    it('reports disconnected when both connections are closed', () => {
      manager.connect();
      // Both never open, so they stay disconnected
      expect(manager.getStatus()).toBe('disconnected');
    });

    it('disconnect() closes both connections', () => {
      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      manager.disconnect();

      expect(MockWebSocket.instances[0].readyState).toBe(3);
      expect(MockWebSocket.instances[1].readyState).toBe(3);
    });
  });

  describe('message handling', () => {
    it('emits candle messages from price connection', () => {
      const messages: WSMessage[] = [];
      manager.onMessage((msg) => messages.push(msg));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();

      const candleData = {
        type: 'candle',
        data: { timestamp: 1000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 100 },
      };
      MockWebSocket.instances[0].simulateMessage(candleData);

      expect(messages).toHaveLength(1);
      expect(messages[0].type).toBe('candle');
    });

    it('emits candles_init messages from price connection', () => {
      const messages: WSMessage[] = [];
      manager.onMessage((msg) => messages.push(msg));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();

      const initData = {
        type: 'candles_init',
        data: [{ timestamp: 1000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 100 }],
      };
      MockWebSocket.instances[0].simulateMessage(initData);

      expect(messages).toHaveLength(1);
      expect(messages[0].type).toBe('candles_init');
    });

    it('emits bot_update messages from bots connection', () => {
      const messages: WSMessage[] = [];
      manager.onMessage((msg) => messages.push(msg));

      manager.connect();
      MockWebSocket.instances[1].simulateOpen();

      const botData = {
        type: 'bot_update',
        data: {
          bot_id: 'test',
          name: 'Test Bot',
          status: 'running',
          uptime_seconds: 100,
          last_activity: null,
          mode: 'paper',
        },
      };
      MockWebSocket.instances[1].simulateMessage(botData);

      expect(messages).toHaveLength(1);
      expect(messages[0].type).toBe('bot_update');
    });

    it('emits status messages from price connection', () => {
      const messages: WSMessage[] = [];
      manager.onMessage((msg) => messages.push(msg));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[0].simulateMessage({ type: 'status', connected: false });

      expect(messages).toHaveLength(1);
      expect(messages[0]).toEqual({ type: 'status', connected: false });
    });

    it('ignores malformed messages', () => {
      const messages: WSMessage[] = [];
      manager.onMessage((msg) => messages.push(msg));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      // Send something that's not a recognized type
      MockWebSocket.instances[0].simulateMessage({ type: 'unknown', data: {} });

      expect(messages).toHaveLength(0);
    });
  });

  describe('exponential backoff reconnection', () => {
    it('attempts reconnection after connection drops', () => {
      vi.spyOn(Math, 'random').mockReturnValue(0);

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      const initialCount = MockWebSocket.instances.length;
      MockWebSocket.instances[0].simulateClose();

      // Advance past first backoff delay (1s)
      vi.advanceTimersByTime(1000);

      expect(MockWebSocket.instances.length).toBeGreaterThan(initialCount);
      vi.restoreAllMocks();
    });

    it('increases delay with each failed attempt', () => {
      vi.spyOn(Math, 'random').mockReturnValue(0);

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      // First disconnect
      MockWebSocket.instances[0].simulateClose();
      const countAfterFirstClose = MockWebSocket.instances.length;

      // After 1s (first backoff), should reconnect
      vi.advanceTimersByTime(1000);
      expect(MockWebSocket.instances.length).toBe(countAfterFirstClose + 1);

      // Second disconnect
      const latestPrice = MockWebSocket.instances[MockWebSocket.instances.length - 1];
      latestPrice.simulateClose();
      const countAfterSecondClose = MockWebSocket.instances.length;

      // After 1s, should NOT have reconnected yet (delay is 2s now)
      vi.advanceTimersByTime(1000);
      expect(MockWebSocket.instances.length).toBe(countAfterSecondClose);

      // After another 1s (total 2s), should reconnect
      vi.advanceTimersByTime(1000);
      expect(MockWebSocket.instances.length).toBe(countAfterSecondClose + 1);

      vi.restoreAllMocks();
    });
  });

  describe('stale data detection', () => {
    it('marks data as stale after 30s disconnect', () => {
      const staleUpdates: StaleDataInfo[] = [];
      manager.onStaleData((info) => staleUpdates.push(info));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      // Disconnect both
      MockWebSocket.instances[0].simulateClose();
      MockWebSocket.instances[1].simulateClose();

      // Advance 30s
      vi.advanceTimersByTime(30000);

      expect(staleUpdates.length).toBeGreaterThanOrEqual(1);
      const lastUpdate = staleUpdates[staleUpdates.length - 1];
      expect(lastUpdate.isStale).toBe(true);
    });

    it('does not mark stale if reconnected within 30s', () => {
      vi.spyOn(Math, 'random').mockReturnValue(0);
      const staleUpdates: StaleDataInfo[] = [];
      manager.onStaleData((info) => staleUpdates.push(info));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      // Disconnect price
      MockWebSocket.instances[0].simulateClose();

      // Advance 15s (less than 30s threshold)
      vi.advanceTimersByTime(15000);

      // Reconnect (the reconnection attempt should have created a new WS)
      const latestInstances = MockWebSocket.instances.filter(
        (ws) => ws.url.includes('/ws/price') && ws.readyState !== 3
      );
      if (latestInstances.length > 0) {
        latestInstances[latestInstances.length - 1].simulateOpen();
      }

      // Advance past 30s total
      vi.advanceTimersByTime(20000);

      // Should not have stale=true
      const staleTrue = staleUpdates.filter((u) => u.isStale);
      expect(staleTrue).toHaveLength(0);

      vi.restoreAllMocks();
    });

    it('tracks lastUpdateTimestamp on message receipt', () => {
      const now = 1700000000000;
      vi.setSystemTime(now);

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();

      MockWebSocket.instances[0].simulateMessage({
        type: 'candle',
        data: { timestamp: 1000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 100 },
      });

      expect(manager.getLastUpdateTimestamp()).toBe(now);
    });
  });

  describe('reconnection events', () => {
    it('triggers reconnect handlers when connection is restored', () => {
      const reconnectCalls: number[] = [];
      manager.onReconnect(() => reconnectCalls.push(1));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      // Disconnect
      MockWebSocket.instances[0].simulateClose();
      MockWebSocket.instances[1].simulateClose();

      // Reconnect both (simulate new connections opening)
      vi.advanceTimersByTime(1000);
      const priceWs = MockWebSocket.instances.filter((ws) => ws.url.includes('/ws/price'));
      const botsWs = MockWebSocket.instances.filter((ws) => ws.url.includes('/ws/bots'));
      priceWs[priceWs.length - 1].simulateOpen();
      botsWs[botsWs.length - 1].simulateOpen();

      expect(reconnectCalls.length).toBeGreaterThanOrEqual(1);
    });

    it('clears stale indicator on reconnection', () => {
      const staleUpdates: StaleDataInfo[] = [];
      manager.onStaleData((info) => staleUpdates.push(info));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();
      MockWebSocket.instances[1].simulateOpen();

      // Disconnect and wait for stale
      MockWebSocket.instances[0].simulateClose();
      MockWebSocket.instances[1].simulateClose();
      vi.advanceTimersByTime(30000);

      // Verify stale was set
      expect(staleUpdates.some((u) => u.isStale)).toBe(true);

      // Reconnect
      vi.advanceTimersByTime(1000);
      const priceWs = MockWebSocket.instances.filter((ws) => ws.url.includes('/ws/price'));
      const botsWs = MockWebSocket.instances.filter((ws) => ws.url.includes('/ws/bots'));
      priceWs[priceWs.length - 1].simulateOpen();
      botsWs[botsWs.length - 1].simulateOpen();

      // Verify stale was cleared
      const lastUpdate = staleUpdates[staleUpdates.length - 1];
      expect(lastUpdate.isStale).toBe(false);
    });
  });

  describe('subscription management', () => {
    it('unsubscribe removes handler', () => {
      const messages: WSMessage[] = [];
      const unsub = manager.onMessage((msg) => messages.push(msg));

      manager.connect();
      MockWebSocket.instances[0].simulateOpen();

      // Send a message
      MockWebSocket.instances[0].simulateMessage({
        type: 'candle',
        data: { timestamp: 1000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 100 },
      });
      expect(messages).toHaveLength(1);

      // Unsubscribe
      unsub();

      // Send another message
      MockWebSocket.instances[0].simulateMessage({
        type: 'candle',
        data: { timestamp: 2000, open: 2, high: 3, low: 1.5, close: 2.5, volume: 200 },
      });
      expect(messages).toHaveLength(1); // Still 1, handler was removed
    });
  });
});
