import { render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { PnLWidget } from './PnLWidget';
import { ThemeProvider } from '../theme';
import type { PnLResponse } from '../types';

// Mock the api module
vi.mock('../services/api', () => ({
  api: {
    getPnL: vi.fn(),
  },
}));

import { api } from '../services/api';

const mockPnLData: PnLResponse = {
  data_available: true,
  weekly_pnl: {
    pnl_usd: 125.50,
    equity_start: 2000.00,
    equity_end: 2125.50,
    start_date: '2024-01-15',
    end_date: '2024-01-21',
  },
  daily_pnl: [
    { date: '2024-01-15', pnl_usd: 42.30, equity_start: 2000.00, equity_end: 2042.30 },
    { date: '2024-01-16', pnl_usd: -15.20, equity_start: 2042.30, equity_end: 2027.10 },
    { date: '2024-01-17', pnl_usd: 0.00, equity_start: 2027.10, equity_end: 2027.10 },
  ],
};

const mockNoData: PnLResponse = {
  data_available: false,
  weekly_pnl: {
    pnl_usd: 0,
    equity_start: 0,
    equity_end: 0,
    start_date: '',
    end_date: '',
  },
  daily_pnl: [],
};

function renderWidget() {
  const onError = vi.fn();
  return render(
    <ThemeProvider>
      <PnLWidget dataSource="pnl" width={300} height={400} onError={onError} />
    </ThemeProvider>
  );
}

describe('PnLWidget', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows loading state initially', () => {
    vi.mocked(api.getPnL).mockReturnValue(new Promise(() => {})); // never resolves
    renderWidget();
    expect(screen.getByText('Loading...')).toBeInTheDocument();
  });

  it('displays "No trade data available" when data_available is false', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockNoData);
    renderWidget();
    await waitFor(() => {
      expect(screen.getByText('No trade data available')).toBeInTheDocument();
    });
  });

  it('displays weekly P/L summary with date range', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockPnLData);
    renderWidget();
    await waitFor(() => {
      expect(screen.getByText(/Weekly.*2024-01-15.*2024-01-21/)).toBeInTheDocument();
    });
  });

  it('displays weekly pnl_usd formatted as USD', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockPnLData);
    renderWidget();
    await waitFor(() => {
      expect(screen.getByText('+$125.50')).toBeInTheDocument();
    });
  });

  it('displays weekly equity start and end', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockPnLData);
    renderWidget();
    await waitFor(() => {
      expect(screen.getByText('$2000.00 → $2125.50')).toBeInTheDocument();
    });
  });

  it('displays daily P/L entries', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockPnLData);
    renderWidget();
    await waitFor(() => {
      expect(screen.getByText('2024-01-15')).toBeInTheDocument();
      expect(screen.getByText('+$42.30')).toBeInTheDocument();
      expect(screen.getByText('2024-01-16')).toBeInTheDocument();
      expect(screen.getByText('-$15.20')).toBeInTheDocument();
      expect(screen.getByText('2024-01-17')).toBeInTheDocument();
      expect(screen.getByText('+$0.00')).toBeInTheDocument();
    });
  });

  it('uses green color for positive pnl values', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockPnLData);
    renderWidget();
    await waitFor(() => {
      const profitEl = screen.getByText('+$125.50');
      expect(profitEl).toHaveStyle({ color: '#00c853' });
    });
  });

  it('uses red color for negative pnl values', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockPnLData);
    renderWidget();
    await waitFor(() => {
      const lossEl = screen.getByText('-$15.20');
      expect(lossEl).toHaveStyle({ color: '#ff1744' });
    });
  });

  it('calls api.getPnL with 7 days', async () => {
    vi.mocked(api.getPnL).mockResolvedValue(mockPnLData);
    renderWidget();
    await waitFor(() => {
      expect(api.getPnL).toHaveBeenCalledWith(7);
    });
  });

  it('calls onError when API fails', async () => {
    const error = new Error('Network error');
    vi.mocked(api.getPnL).mockRejectedValue(error);
    const onError = vi.fn();
    render(
      <ThemeProvider>
        <PnLWidget dataSource="pnl" width={300} height={400} onError={onError} />
      </ThemeProvider>
    );
    await waitFor(() => {
      expect(onError).toHaveBeenCalledWith(error);
    });
  });
});
