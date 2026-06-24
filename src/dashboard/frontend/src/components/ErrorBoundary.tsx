import { Component, type ErrorInfo, type ReactNode } from 'react';
import { theme } from '../theme';

interface ErrorBoundaryProps {
  /** Name of the widget displayed in fallback UI */
  widgetName: string;
  /** Callback for error reporting/logging */
  onError?: (error: Error) => void;
  /** Child components to render */
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

/**
 * ErrorBoundary wraps individual widgets to catch unhandled render errors.
 *
 * Each widget gets its own ErrorBoundary so that one widget crashing
 * does not affect sibling widgets. The fallback UI shows the widget name,
 * error message, and a Retry button to reset the error state.
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    this.props.onError?.(error);
    // Log error info for debugging
    console.error(
      `[ErrorBoundary] Widget "${this.props.widgetName}" crashed:`,
      error,
      info.componentStack
    );
  }

  handleRetry = (): void => {
    this.setState({ hasError: false, error: null });
  };

  render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div style={styles.container}>
          <div style={styles.icon}>⚠️</div>
          <h3 style={styles.title}>{this.props.widgetName}</h3>
          <p style={styles.message}>
            {this.state.error?.message || 'An unexpected error occurred'}
          </p>
          <button
            style={styles.retryButton}
            onClick={this.handleRetry}
            onMouseEnter={(e) => {
              (e.target as HTMLButtonElement).style.backgroundColor =
                theme.colors.surfaceHover;
            }}
            onMouseLeave={(e) => {
              (e.target as HTMLButtonElement).style.backgroundColor =
                theme.colors.surface;
            }}
          >
            Retry
          </button>
        </div>
      );
    }

    return this.props.children;
  }
}

const styles: Record<string, React.CSSProperties> = {
  container: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    height: '100%',
    width: '100%',
    padding: theme.spacing.lg,
    backgroundColor: theme.colors.surface,
    borderRadius: theme.borderRadius.md,
    border: `1px solid ${theme.colors.border}`,
    boxSizing: 'border-box',
  },
  icon: {
    fontSize: theme.fontSize.xxl,
    marginBottom: theme.spacing.sm,
  },
  title: {
    margin: `0 0 ${theme.spacing.sm} 0`,
    fontFamily: theme.fonts.sans,
    fontSize: theme.fontSize.lg,
    color: theme.colors.warning,
  },
  message: {
    margin: `0 0 ${theme.spacing.md} 0`,
    fontFamily: theme.fonts.mono,
    fontSize: theme.fontSize.sm,
    color: theme.colors.text.secondary,
    textAlign: 'center' as const,
    wordBreak: 'break-word' as const,
    maxWidth: '100%',
  },
  retryButton: {
    padding: `${theme.spacing.sm} ${theme.spacing.md}`,
    backgroundColor: theme.colors.surface,
    color: theme.colors.text.primary,
    border: `1px solid ${theme.colors.border}`,
    borderRadius: theme.borderRadius.sm,
    fontFamily: theme.fonts.sans,
    fontSize: theme.fontSize.sm,
    cursor: 'pointer',
    transition: 'background-color 0.2s ease',
  },
};
