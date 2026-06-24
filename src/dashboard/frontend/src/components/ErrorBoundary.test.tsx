import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import type React from 'react';
import { ErrorBoundary } from './ErrorBoundary';

// A component that throws during render
function ThrowingWidget({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) {
    throw new Error('Widget render failed');
  }
  return <div data-testid="widget-content">Widget works</div>;
}

// Suppress console.error noise from React error boundaries in tests
beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('ErrorBoundary', () => {
  it('renders children when no error occurs', () => {
    render(
      <ErrorBoundary widgetName="TestWidget">
        <div data-testid="child">Hello</div>
      </ErrorBoundary>
    );

    expect(screen.getByTestId('child')).toBeInTheDocument();
    expect(screen.getByText('Hello')).toBeInTheDocument();
  });

  it('displays fallback UI with widget name when child throws', () => {
    render(
      <ErrorBoundary widgetName="CandlestickChart">
        <ThrowingWidget shouldThrow={true} />
      </ErrorBoundary>
    );

    expect(screen.getByText('CandlestickChart')).toBeInTheDocument();
    expect(screen.queryByTestId('widget-content')).not.toBeInTheDocument();
  });

  it('displays the error message in fallback UI', () => {
    render(
      <ErrorBoundary widgetName="PnLWidget">
        <ThrowingWidget shouldThrow={true} />
      </ErrorBoundary>
    );

    expect(screen.getByText('Widget render failed')).toBeInTheDocument();
  });

  it('provides a Retry button that resets error state', () => {
    const { rerender } = render(
      <ErrorBoundary widgetName="TradeTable">
        <ThrowingWidget shouldThrow={true} />
      </ErrorBoundary>
    );

    // Fallback should be shown
    expect(screen.getByText('TradeTable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();

    // After clicking Retry, the boundary resets and tries to render children again
    // Since ThrowingWidget still throws, it will show fallback again
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

    // It re-renders children — since shouldThrow is still true, it catches again
    expect(screen.getByText('TradeTable')).toBeInTheDocument();

    // Now re-render with a non-throwing child to verify reset works
    rerender(
      <ErrorBoundary widgetName="TradeTable">
        <ThrowingWidget shouldThrow={false} />
      </ErrorBoundary>
    );

    // After retry with fixed child, widget content should show
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    // The rerender already fixed the child, so after the boundary resets it renders fine
    // But since rerender already happened, the boundary state was already reset by React
    // Let's verify the widget content is visible
    expect(screen.getByTestId('widget-content')).toBeInTheDocument();
  });

  it('calls onError callback when error is caught', () => {
    const onError = vi.fn();

    render(
      <ErrorBoundary widgetName="AlertPanel" onError={onError}>
        <ThrowingWidget shouldThrow={true} />
      </ErrorBoundary>
    );

    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(expect.any(Error));
    expect(onError.mock.calls[0][0].message).toBe('Widget render failed');
  });

  it('does not call onError when no error occurs', () => {
    const onError = vi.fn();

    render(
      <ErrorBoundary widgetName="TestWidget" onError={onError}>
        <div>No error here</div>
      </ErrorBoundary>
    );

    expect(onError).not.toHaveBeenCalled();
  });

  it('sibling widgets remain functional when one crashes', () => {
    render(
      <div>
        <ErrorBoundary widgetName="CrashingWidget">
          <ThrowingWidget shouldThrow={true} />
        </ErrorBoundary>
        <ErrorBoundary widgetName="HealthyWidget">
          <div data-testid="healthy">I am fine</div>
        </ErrorBoundary>
      </div>
    );

    // Crashing widget shows fallback
    expect(screen.getByText('CrashingWidget')).toBeInTheDocument();
    expect(screen.getByText('Widget render failed')).toBeInTheDocument();

    // Healthy widget still renders normally
    expect(screen.getByTestId('healthy')).toBeInTheDocument();
    expect(screen.getByText('I am fine')).toBeInTheDocument();
  });

  it('displays default message when error has no message', () => {
    function ThrowEmpty(): React.ReactNode {
      throw new Error('');
    }

    render(
      <ErrorBoundary widgetName="EmptyError">
        <ThrowEmpty />
      </ErrorBoundary>
    );

    expect(screen.getByText('An unexpected error occurred')).toBeInTheDocument();
  });
});
