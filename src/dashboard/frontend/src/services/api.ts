import axios, { type AxiosInstance, AxiosError } from 'axios';
import type {
  HealthResponse,
  Candle,
  BotInfo,
  Trade,
  Alert,
  Signal,
  BottomSignal,
  PnLResponse,
  ParamMeta,
  ConfigUpdateResult,
} from '../types';

/**
 * API error wrapper for typed error handling.
 */
export class ApiError extends Error {
  status: number;
  details: Record<string, unknown> | null;

  constructor(message: string, status: number, details: Record<string, unknown> | null = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.details = details;
  }
}

/**
 * REST API client for the Trading Dashboard backend.
 * Uses relative URLs since Vite dev server proxies /api to localhost:8000.
 */
class ApiClient {
  private client: AxiosInstance;

  constructor() {
    this.client = axios.create({
      baseURL: '/api',
      timeout: 10000,
      headers: {
        'Content-Type': 'application/json',
      },
    });
  }

  /**
   * Wraps axios errors into typed ApiError instances.
   */
  private handleError(error: unknown): never {
    if (error instanceof AxiosError) {
      const status = error.response?.status ?? 0;
      const data = error.response?.data as Record<string, unknown> | undefined;
      const message = (data?.error as string) ?? error.message ?? 'Request failed';
      const details = (data?.details as Record<string, unknown>) ?? null;
      throw new ApiError(message, status, details);
    }
    throw new ApiError('An unexpected error occurred', 0);
  }

  // --- Health ---

  async getHealth(): Promise<HealthResponse> {
    try {
      const { data } = await this.client.get<HealthResponse>('/health');
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  // --- Candles ---

  async getCandles(interval: string = '1h', limit: number = 200): Promise<Candle[]> {
    try {
      const { data } = await this.client.get<Candle[]>('/candles', {
        params: { interval, limit },
      });
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  // --- Bots ---

  async getBots(): Promise<BotInfo[]> {
    try {
      const { data } = await this.client.get<BotInfo[]>('/bots');
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  async startBot(botId: string): Promise<BotInfo> {
    try {
      const { data } = await this.client.post<BotInfo>(`/bots/${botId}/start`);
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  async stopBot(botId: string): Promise<BotInfo> {
    try {
      const { data } = await this.client.post<BotInfo>(`/bots/${botId}/stop`);
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  // --- Bot Config ---

  async getBotConfig(botId: string): Promise<ParamMeta[]> {
    try {
      const { data } = await this.client.get<ParamMeta[]>(`/bots/${botId}/config`);
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  async updateBotConfig(
    botId: string,
    params: Record<string, string | number | boolean>
  ): Promise<ConfigUpdateResult> {
    try {
      const { data } = await this.client.put<ConfigUpdateResult>(
        `/bots/${botId}/config`,
        params
      );
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  // --- P/L ---

  async getPnL(days: number = 7): Promise<PnLResponse> {
    try {
      const { data } = await this.client.get<PnLResponse>('/pnl', {
        params: { days },
      });
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  // --- Trades ---

  async getTrades(limit: number = 50, bot?: string): Promise<Trade[]> {
    try {
      const params: Record<string, string | number> = { limit };
      if (bot) {
        params.bot = bot;
      }
      const { data } = await this.client.get<Trade[]>('/trades', { params });
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  // --- Alerts ---

  async getAlerts(limit: number = 50, type?: string): Promise<Alert[]> {
    try {
      const params: Record<string, string | number> = { limit };
      if (type) {
        params.type = type;
      }
      const { data } = await this.client.get<Alert[]>('/alerts', { params });
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  // --- Signals ---

  async getSignals(from?: number, to?: number): Promise<Signal[]> {
    try {
      const params: Record<string, number> = {};
      if (from !== undefined) {
        params.from = from;
      }
      if (to !== undefined) {
        params.to = to;
      }
      const { data } = await this.client.get<Signal[]>('/signals', { params });
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }

  async getBottomSignals(): Promise<BottomSignal[]> {
    try {
      const { data } = await this.client.get<BottomSignal[]>('/signals/bottom');
      return data;
    } catch (error) {
      this.handleError(error);
    }
  }
}

/** Singleton API client instance */
export const api = new ApiClient();
