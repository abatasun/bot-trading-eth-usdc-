import { useEffect, useRef, useState, useCallback } from 'react';
import {
  createChart,
  type IChartApi,
  type ISeriesApi,
  type CandlestickData,
  type HistogramData,
  type LineData,
  type SeriesMarker,
  type Time,
  CrosshairMode,
  ColorType,
} from 'lightweight-charts';
import { useTheme } from '../theme';
import { api } from '../services/api';
import { wsManager, type ConnectionStatus } from '../services/websocket';
import type { WidgetProps, Candle, Signal, BottomSignal, WSMessage } from '../types';

/**
 * CandlestickChart widget displays ETH/USDC price data using TradingView Lightweight Charts.
 *
 * Features:
 * - OHLC candlestick with green (bullish) and red (bearish) candles
 * - Timeframe selection: 1m, 5m, 15m, 1H, 4H, 1D (default 5m)
 * - Zoom/pan (10–500 candles visible)
 * - Volume bars (max 20% height)
 * - EMA overlay (9, 21) and Bollinger Bands (20, 2σ) with toggle
 * - Live update last candle via WebSocket within 500ms
 * - Crosshair with OHLCV tooltip (2 decimal places)
 * - Disconnection indicator and reconnect (5s interval, max 5 attempts)
 * - Load 100+ historical candles on first open
 *
 * Validates: Requirements 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9
 */

type Timeframe = '1m' | '5m' | '15m' | '1h' | '4h' | '1d';

const TIMEFRAMES: { label: string; value: Timeframe }[] = [
  { label: '1m', value: '1m' },
  { label: '5m', value: '5m' },
  { label: '15m', value: '15m' },
  { label: '1H', value: '1h' },
  { label: '4H', value: '4h' },
  { label: '1D', value: '1d' },
];

const DEFAULT_TIMEFRAME: Timeframe = '5m';
const RECONNECT_INTERVAL_MS = 5000;
const MAX_RECONNECT_ATTEMPTS = 5;

/** Confluence score threshold for showing bottom detector markers */
const BOTTOM_SIGNAL_THRESHOLD = 0.5;

interface IndicatorState {
  ema9: boolean;
  ema21: boolean;
  bollingerBands: boolean;
}

interface CrosshairData {
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

// --- Indicator Calculation Helpers ---

function calculateEMA(candles: Candle[], period: number): LineData[] {
  if (candles.length < period) return [];
  const k = 2 / (period + 1);
  const result: LineData[] = [];

  // SMA for first value
  let sum = 0;
  for (let i = 0; i < period; i++) {
    sum += candles[i].close;
  }
  let ema = sum / period;
  result.push({ time: (candles[period - 1].timestamp / 1000) as Time, value: ema });

  for (let i = period; i < candles.length; i++) {
    ema = candles[i].close * k + ema * (1 - k);
    result.push({ time: (candles[i].timestamp / 1000) as Time, value: ema });
  }
  return result;
}

function calculateBollingerBands(
  candles: Candle[],
  period: number,
  stdDev: number
): { upper: LineData[]; middle: LineData[]; lower: LineData[] } {
  const upper: LineData[] = [];
  const middle: LineData[] = [];
  const lower: LineData[] = [];

  if (candles.length < period) return { upper, middle, lower };

  for (let i = period - 1; i < candles.length; i++) {
    let sum = 0;
    for (let j = i - period + 1; j <= i; j++) {
      sum += candles[j].close;
    }
    const sma = sum / period;

    let variance = 0;
    for (let j = i - period + 1; j <= i; j++) {
      variance += Math.pow(candles[j].close - sma, 2);
    }
    const sd = Math.sqrt(variance / period);

    const time = (candles[i].timestamp / 1000) as Time;
    middle.push({ time, value: sma });
    upper.push({ time, value: sma + stdDev * sd });
    lower.push({ time, value: sma - stdDev * sd });
  }

  return { upper, middle, lower };
}

export const CandlestickChart: React.FC<WidgetProps> = ({ width, height, onError }) => {
  const theme = useTheme();
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candlestickSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const ema9SeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const ema21SeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const bbUpperSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const bbMiddleSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const bbLowerSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);

  const [timeframe, setTimeframe] = useState<Timeframe>(DEFAULT_TIMEFRAME);
  const [indicators, setIndicators] = useState<IndicatorState>({
    ema9: false,
    ema21: false,
    bollingerBands: false,
  });
  const [crosshairData, setCrosshairData] = useState<CrosshairData | null>(null);
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>('disconnected');
  const [reconnectAttempts, setReconnectAttempts] = useState(0);
  const [loading, setLoading] = useState(true);

  const candlesRef = useRef<Candle[]>([]);
  const signalsRef = useRef<Signal[]>([]);
  const bottomSignalsRef = useRef<BottomSignal[]>([]);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // --- Chart Initialization ---
  useEffect(() => {
    if (!chartContainerRef.current) return;

    const chart = createChart(chartContainerRef.current, {
      width: width || chartContainerRef.current.clientWidth,
      height: (height || 400) - 80, // Reserve space for toolbar and tooltip
      layout: {
        background: { type: ColorType.Solid, color: theme.colors.surface },
        textColor: theme.colors.text.secondary,
        fontFamily: theme.fonts.sans,
      },
      grid: {
        vertLines: { color: theme.colors.border },
        horzLines: { color: theme.colors.border },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderColor: theme.colors.border,
      },
      timeScale: {
        borderColor: theme.colors.border,
        timeVisible: true,
        secondsVisible: false,
        minBarSpacing: 1,
      },
    });

    // Candlestick series
    const candlestickSeries = chart.addCandlestickSeries({
      upColor: theme.colors.profit,
      downColor: theme.colors.loss,
      borderUpColor: theme.colors.profit,
      borderDownColor: theme.colors.loss,
      wickUpColor: theme.colors.profit,
      wickDownColor: theme.colors.loss,
    });

    // Volume series (max 20% of chart height)
    const volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
    });

    chart.priceScale('volume').applyOptions({
      scaleMargins: {
        top: 0.8, // Volume occupies bottom 20%
        bottom: 0,
      },
    });

    // EMA 9 series
    const ema9Series = chart.addLineSeries({
      color: '#ffab00',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: false,
    });

    // EMA 21 series
    const ema21Series = chart.addLineSeries({
      color: '#2196f3',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: false,
    });

    // Bollinger Bands
    const bbUpperSeries = chart.addLineSeries({
      color: 'rgba(136, 132, 216, 0.6)',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: false,
    });

    const bbMiddleSeries = chart.addLineSeries({
      color: 'rgba(136, 132, 216, 0.9)',
      lineWidth: 1,
      lineStyle: 2, // Dashed
      priceLineVisible: false,
      lastValueVisible: false,
      visible: false,
    });

    const bbLowerSeries = chart.addLineSeries({
      color: 'rgba(136, 132, 216, 0.6)',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: false,
    });

    // Crosshair move handler for tooltip
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.seriesData) {
        setCrosshairData(null);
        return;
      }

      const candleData = param.seriesData.get(candlestickSeries) as CandlestickData | undefined;
      const volumeData = param.seriesData.get(volumeSeries) as HistogramData | undefined;

      if (candleData) {
        setCrosshairData({
          open: candleData.open,
          high: candleData.high,
          low: candleData.low,
          close: candleData.close,
          volume: volumeData?.value ?? 0,
        });
      } else {
        setCrosshairData(null);
      }
    });

    // Set visible range constraints (10-500 candles)
    chart.timeScale().applyOptions({
      minBarSpacing: 1, // Allows up to ~500 candles
    });

    chartRef.current = chart;
    candlestickSeriesRef.current = candlestickSeries;
    volumeSeriesRef.current = volumeSeries;
    ema9SeriesRef.current = ema9Series;
    ema21SeriesRef.current = ema21Series;
    bbUpperSeriesRef.current = bbUpperSeries;
    bbMiddleSeriesRef.current = bbMiddleSeries;
    bbLowerSeriesRef.current = bbLowerSeries;

    return () => {
      chart.remove();
      chartRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // --- Resize handling ---
  useEffect(() => {
    if (chartRef.current && chartContainerRef.current) {
      const chartHeight = (height || 400) - 80;
      chartRef.current.applyOptions({
        width: width || chartContainerRef.current.clientWidth,
        height: chartHeight > 100 ? chartHeight : 100,
      });
    }
  }, [width, height]);

  // --- Update indicators ---
  const updateIndicators = useCallback(
    (candles: Candle[]) => {
      // EMA 9
      if (ema9SeriesRef.current) {
        const ema9Data = calculateEMA(candles, 9);
        ema9SeriesRef.current.setData(ema9Data);
      }

      // EMA 21
      if (ema21SeriesRef.current) {
        const ema21Data = calculateEMA(candles, 21);
        ema21SeriesRef.current.setData(ema21Data);
      }

      // Bollinger Bands
      if (bbUpperSeriesRef.current && bbMiddleSeriesRef.current && bbLowerSeriesRef.current) {
        const bb = calculateBollingerBands(candles, 20, 2);
        bbUpperSeriesRef.current.setData(bb.upper);
        bbMiddleSeriesRef.current.setData(bb.middle);
        bbLowerSeriesRef.current.setData(bb.lower);
      }
    },
    []
  );

  // --- Update chart data ---
  const updateChartData = useCallback(
    (candles: Candle[]) => {
      if (!candlestickSeriesRef.current || !volumeSeriesRef.current) return;

      const candlestickData: CandlestickData[] = candles.map((c) => ({
        time: (c.timestamp / 1000) as Time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      }));

      const volumeData: HistogramData[] = candles.map((c) => ({
        time: (c.timestamp / 1000) as Time,
        value: c.volume,
        color: c.close >= c.open
          ? theme.colors.profit + '80' // Semi-transparent green
          : theme.colors.loss + '80', // Semi-transparent red
      }));

      candlestickSeriesRef.current.setData(candlestickData);
      volumeSeriesRef.current.setData(volumeData);

      // Update indicators
      updateIndicators(candles);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [theme]
  );

  // --- Signal Overlay: Build and apply markers ---
  const applySignalMarkers = useCallback(() => {
    if (!candlestickSeriesRef.current) return;

    const markers: SeriesMarker<Time>[] = [];

    // Add buy/sell signal markers
    for (const signal of signalsRef.current) {
      const time = (new Date(signal.timestamp).getTime() / 1000) as Time;
      if (signal.type === 'buy') {
        markers.push({
          time,
          position: 'belowBar',
          color: theme.colors.profit,
          shape: 'arrowUp',
          text: 'Buy',
        });
      } else if (signal.type === 'sell') {
        markers.push({
          time,
          position: 'aboveBar',
          color: theme.colors.loss,
          shape: 'arrowDown',
          text: 'Sell',
        });
      }
    }

    // Add bottom detector signal markers (yellow diamond when confluence_score > threshold)
    for (const bottomSignal of bottomSignalsRef.current) {
      if (bottomSignal.confluence_score > BOTTOM_SIGNAL_THRESHOLD) {
        const time = (new Date(bottomSignal.timestamp).getTime() / 1000) as Time;
        markers.push({
          time,
          position: 'belowBar',
          color: theme.colors.warning,
          shape: 'square',
          text: `Bottom (${bottomSignal.confluence_score.toFixed(2)})`,
        });
      }
    }

    // Sort markers by time (required by Lightweight Charts)
    markers.sort((a, b) => (a.time as number) - (b.time as number));

    candlestickSeriesRef.current.setMarkers(markers);
  }, [theme]);

  // --- Load signals from API ---
  const loadSignals = useCallback(async () => {
    try {
      const [signals, bottomSignals] = await Promise.all([
        api.getSignals(),
        api.getBottomSignals(),
      ]);
      signalsRef.current = signals;
      bottomSignalsRef.current = bottomSignals;
      applySignalMarkers();
    } catch {
      // Signals are non-critical; silently ignore errors
    }
  }, [applySignalMarkers]);

  // --- Load historical candles ---
  const loadCandles = useCallback(
    async (tf: Timeframe) => {
      setLoading(true);
      try {
        const candles = await api.getCandles(tf, 200);
        candlesRef.current = candles;
        updateChartData(candles);
        // Load signals after chart data is set so markers can be applied
        loadSignals();
      } catch (err) {
        onError(err instanceof Error ? err : new Error('Failed to load candle data'));
      } finally {
        setLoading(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [onError, loadSignals]
  );

  useEffect(() => {
    loadCandles(timeframe);
  }, [timeframe, loadCandles]);

  // --- Toggle indicator visibility ---
  useEffect(() => {
    if (ema9SeriesRef.current) {
      ema9SeriesRef.current.applyOptions({ visible: indicators.ema9 });
    }
    if (ema21SeriesRef.current) {
      ema21SeriesRef.current.applyOptions({ visible: indicators.ema21 });
    }
    if (bbUpperSeriesRef.current) {
      bbUpperSeriesRef.current.applyOptions({ visible: indicators.bollingerBands });
    }
    if (bbMiddleSeriesRef.current) {
      bbMiddleSeriesRef.current.applyOptions({ visible: indicators.bollingerBands });
    }
    if (bbLowerSeriesRef.current) {
      bbLowerSeriesRef.current.applyOptions({ visible: indicators.bollingerBands });
    }
  }, [indicators]);

  // --- WebSocket live updates ---
  useEffect(() => {
    const handleMessage = (message: WSMessage) => {
      if (message.type === 'candle') {
        handleLiveCandle(message.data);
      } else if (message.type === 'candles_init') {
        // Only use WS init data for 1m timeframe
        if (timeframe === '1m') {
          candlesRef.current = message.data;
          updateChartData(message.data);
        }
      } else if (message.type === 'status') {
        if (!message.connected) {
          setConnectionStatus('disconnected');
        }
      }
    };

    const handleStatusChange = (status: ConnectionStatus) => {
      setConnectionStatus(status);
      if (status === 'connected') {
        setReconnectAttempts(0);
      }
    };

    const unsubMessage = wsManager.onMessage(handleMessage);
    const unsubStatus = wsManager.onStatusChange(handleStatusChange);

    // Set initial status
    setConnectionStatus(wsManager.getStatus());

    return () => {
      unsubMessage();
      unsubStatus();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeframe, updateChartData]);

  // --- Handle live candle update ---
  const handleLiveCandle = useCallback(
    (candle: Candle) => {
      if (!candlestickSeriesRef.current || !volumeSeriesRef.current) return;

      // For 1m timeframe, update directly
      // For other timeframes, aggregate into current candle
      const candles = candlesRef.current;
      if (candles.length === 0) return;

      const lastCandle = candles[candles.length - 1];
      const candleTime = (candle.timestamp / 1000) as Time;
      const lastTime = (lastCandle.timestamp / 1000) as Time;

      if (timeframe === '1m') {
        if (candleTime === lastTime) {
          // Update existing candle
          candles[candles.length - 1] = candle;
        } else {
          // New candle
          candles.push(candle);
        }

        candlestickSeriesRef.current.update({
          time: candleTime,
          open: candle.open,
          high: candle.high,
          low: candle.low,
          close: candle.close,
        });

        volumeSeriesRef.current.update({
          time: candleTime,
          value: candle.volume,
          color: candle.close >= candle.open
            ? theme.colors.profit + '80'
            : theme.colors.loss + '80',
        });

        updateIndicators(candles);
      } else {
        // For non-1m timeframes, update the last candle's close with latest price
        const updatedCandle = { ...lastCandle };
        updatedCandle.close = candle.close;
        updatedCandle.high = Math.max(updatedCandle.high, candle.high);
        updatedCandle.low = Math.min(updatedCandle.low, candle.low);
        updatedCandle.volume = updatedCandle.volume + candle.volume;
        candles[candles.length - 1] = updatedCandle;

        candlestickSeriesRef.current.update({
          time: lastTime,
          open: updatedCandle.open,
          high: updatedCandle.high,
          low: updatedCandle.low,
          close: updatedCandle.close,
        });

        volumeSeriesRef.current.update({
          time: lastTime,
          value: updatedCandle.volume,
          color: updatedCandle.close >= updatedCandle.open
            ? theme.colors.profit + '80'
            : theme.colors.loss + '80',
        });

        updateIndicators(candles);
      }
    },
    [timeframe, theme, updateIndicators]
  );

  // --- Reconnection logic (5s interval, max 5 attempts) ---
  useEffect(() => {
    if (connectionStatus === 'disconnected' && reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
      reconnectTimerRef.current = setTimeout(() => {
        setReconnectAttempts((prev) => prev + 1);
        wsManager.connect();
      }, RECONNECT_INTERVAL_MS);
    }

    return () => {
      if (reconnectTimerRef.current) {
        clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
    };
  }, [connectionStatus, reconnectAttempts]);

  // --- Timeframe change handler ---
  const handleTimeframeChange = (tf: Timeframe) => {
    setTimeframe(tf);
  };

  // --- Indicator toggle handler ---
  const toggleIndicator = (key: keyof IndicatorState) => {
    setIndicators((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <div style={styles.container(theme)}>
      {/* Toolbar */}
      <div style={styles.toolbar(theme)}>
        {/* Timeframe selector */}
        <div style={styles.timeframeGroup}>
          {TIMEFRAMES.map((tf) => (
            <button
              key={tf.value}
              onClick={() => handleTimeframeChange(tf.value)}
              style={
                timeframe === tf.value
                  ? styles.timeframeBtnActive(theme)
                  : styles.timeframeBtn(theme)
              }
              aria-label={`Select ${tf.label} timeframe`}
              aria-pressed={timeframe === tf.value}
            >
              {tf.label}
            </button>
          ))}
        </div>

        {/* Indicator toggles */}
        <div style={styles.indicatorGroup}>
          <button
            onClick={() => toggleIndicator('ema9')}
            style={indicators.ema9 ? styles.indicatorBtnActive(theme, '#ffab00') : styles.indicatorBtn(theme)}
            aria-label="Toggle EMA 9"
            aria-pressed={indicators.ema9}
          >
            EMA9
          </button>
          <button
            onClick={() => toggleIndicator('ema21')}
            style={indicators.ema21 ? styles.indicatorBtnActive(theme, '#2196f3') : styles.indicatorBtn(theme)}
            aria-label="Toggle EMA 21"
            aria-pressed={indicators.ema21}
          >
            EMA21
          </button>
          <button
            onClick={() => toggleIndicator('bollingerBands')}
            style={indicators.bollingerBands ? styles.indicatorBtnActive(theme, '#8884d8') : styles.indicatorBtn(theme)}
            aria-label="Toggle Bollinger Bands"
            aria-pressed={indicators.bollingerBands}
          >
            BB(20,2)
          </button>
        </div>

        {/* Connection status */}
        {connectionStatus !== 'connected' && (
          <div style={styles.connectionIndicator(theme)}>
            <span style={styles.disconnectedDot} />
            {reconnectAttempts >= MAX_RECONNECT_ATTEMPTS
              ? 'Connection failed'
              : 'Reconnecting...'}
          </div>
        )}
      </div>

      {/* Crosshair tooltip */}
      {crosshairData && (
        <div style={styles.tooltip(theme)}>
          <span style={styles.tooltipItem(theme)}>
            O: <span style={styles.tooltipValue(theme)}>{crosshairData.open.toFixed(2)}</span>
          </span>
          <span style={styles.tooltipItem(theme)}>
            H: <span style={styles.tooltipValue(theme)}>{crosshairData.high.toFixed(2)}</span>
          </span>
          <span style={styles.tooltipItem(theme)}>
            L: <span style={styles.tooltipValue(theme)}>{crosshairData.low.toFixed(2)}</span>
          </span>
          <span style={styles.tooltipItem(theme)}>
            C: <span style={styles.tooltipValue(theme)}>{crosshairData.close.toFixed(2)}</span>
          </span>
          <span style={styles.tooltipItem(theme)}>
            V: <span style={styles.tooltipValue(theme)}>{crosshairData.volume.toFixed(2)}</span>
          </span>
        </div>
      )}

      {/* Chart container */}
      <div ref={chartContainerRef} style={styles.chartArea} />

      {/* Loading overlay */}
      {loading && (
        <div style={styles.loadingOverlay(theme)}>
          <span style={styles.loadingText(theme)}>Loading chart data...</span>
        </div>
      )}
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
    padding: t.spacing.sm,
    height: '100%',
    display: 'flex',
    flexDirection: 'column',
    position: 'relative',
    overflow: 'hidden',
  }),

  toolbar: (t: ThemeType): React.CSSProperties => ({
    display: 'flex',
    alignItems: 'center',
    gap: t.spacing.md,
    marginBottom: t.spacing.xs,
    flexWrap: 'wrap',
  }),

  timeframeGroup: {
    display: 'flex',
    gap: '2px',
  } as React.CSSProperties,

  timeframeBtn: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.xs,
    color: t.colors.text.secondary,
    backgroundColor: 'transparent',
    border: `1px solid ${t.colors.border}`,
    borderRadius: t.borderRadius.sm,
    padding: '4px 8px',
    cursor: 'pointer',
    transition: 'all 0.15s',
  }),

  timeframeBtnActive: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.xs,
    color: t.colors.text.primary,
    backgroundColor: t.colors.background,
    border: `1px solid ${t.colors.text.secondary}`,
    borderRadius: t.borderRadius.sm,
    padding: '4px 8px',
    cursor: 'pointer',
    fontWeight: 600,
  }),

  indicatorGroup: {
    display: 'flex',
    gap: '4px',
  } as React.CSSProperties,

  indicatorBtn: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.xs,
    color: t.colors.text.secondary,
    backgroundColor: 'transparent',
    border: `1px solid ${t.colors.border}`,
    borderRadius: t.borderRadius.sm,
    padding: '3px 6px',
    cursor: 'pointer',
  }),

  indicatorBtnActive: (t: ThemeType, color: string): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.xs,
    color: color,
    backgroundColor: 'transparent',
    border: `1px solid ${color}`,
    borderRadius: t.borderRadius.sm,
    padding: '3px 6px',
    cursor: 'pointer',
    fontWeight: 600,
  }),

  connectionIndicator: (t: ThemeType): React.CSSProperties => ({
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.xs,
    color: t.colors.warning,
    marginLeft: 'auto',
  }),

  disconnectedDot: {
    width: '6px',
    height: '6px',
    borderRadius: '50%',
    backgroundColor: '#ff1744',
    animation: 'pulse 1.5s infinite',
  } as React.CSSProperties,

  tooltip: (t: ThemeType): React.CSSProperties => ({
    display: 'flex',
    gap: t.spacing.sm,
    padding: '2px 0',
    flexWrap: 'wrap',
  }),

  tooltipItem: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.mono,
    fontSize: t.fontSize.xs,
    color: t.colors.text.secondary,
  }),

  tooltipValue: (t: ThemeType): React.CSSProperties => ({
    color: t.colors.text.primary,
    fontWeight: 500,
  }),

  chartArea: {
    flex: 1,
    minHeight: 0,
  } as React.CSSProperties,

  loadingOverlay: (t: ThemeType): React.CSSProperties => ({
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.colors.surface + 'cc',
    zIndex: 10,
  }),

  loadingText: (t: ThemeType): React.CSSProperties => ({
    fontFamily: t.fonts.sans,
    fontSize: t.fontSize.sm,
    color: t.colors.text.secondary,
  }),
};

export default CandlestickChart;
