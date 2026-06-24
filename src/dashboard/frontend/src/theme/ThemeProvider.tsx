import { createContext, useContext, useEffect, type ReactNode } from 'react';
import { theme, type Theme } from './theme';

const ThemeContext = createContext<Theme>(theme);

interface ThemeProviderProps {
  children: ReactNode;
}

/**
 * ThemeProvider applies the Dark Pro theme globally via CSS custom properties
 * and provides the theme object through React Context.
 *
 * Usage:
 * ```tsx
 * <ThemeProvider>
 *   <App />
 * </ThemeProvider>
 * ```
 */
export function ThemeProvider({ children }: ThemeProviderProps) {
  useEffect(() => {
    const root = document.documentElement;

    // Colors
    root.style.setProperty('--color-background', theme.colors.background);
    root.style.setProperty('--color-surface', theme.colors.surface);
    root.style.setProperty('--color-surface-hover', theme.colors.surfaceHover);
    root.style.setProperty('--color-border', theme.colors.border);
    root.style.setProperty('--color-text-primary', theme.colors.text.primary);
    root.style.setProperty('--color-text-secondary', theme.colors.text.secondary);
    root.style.setProperty('--color-profit', theme.colors.profit);
    root.style.setProperty('--color-loss', theme.colors.loss);
    root.style.setProperty('--color-warning', theme.colors.warning);
    root.style.setProperty('--color-info', theme.colors.info);

    // Fonts
    root.style.setProperty('--font-mono', theme.fonts.mono);
    root.style.setProperty('--font-sans', theme.fonts.sans);

    // Font sizes
    root.style.setProperty('--font-size-xs', theme.fontSize.xs);
    root.style.setProperty('--font-size-sm', theme.fontSize.sm);
    root.style.setProperty('--font-size-md', theme.fontSize.md);
    root.style.setProperty('--font-size-lg', theme.fontSize.lg);
    root.style.setProperty('--font-size-xl', theme.fontSize.xl);
    root.style.setProperty('--font-size-xxl', theme.fontSize.xxl);

    // Spacing
    root.style.setProperty('--spacing-xs', theme.spacing.xs);
    root.style.setProperty('--spacing-sm', theme.spacing.sm);
    root.style.setProperty('--spacing-md', theme.spacing.md);
    root.style.setProperty('--spacing-lg', theme.spacing.lg);
    root.style.setProperty('--spacing-xl', theme.spacing.xl);

    // Border radius
    root.style.setProperty('--border-radius-sm', theme.borderRadius.sm);
    root.style.setProperty('--border-radius-md', theme.borderRadius.md);
    root.style.setProperty('--border-radius-lg', theme.borderRadius.lg);

    // Apply base styles to body
    document.body.style.backgroundColor = theme.colors.background;
    document.body.style.color = theme.colors.text.primary;
    document.body.style.fontFamily = theme.fonts.sans;
    document.body.style.fontSize = theme.fontSize.md;
    document.body.style.margin = '0';
    document.body.style.padding = '0';
  }, []);

  return (
    <ThemeContext.Provider value={theme}>
      {children}
    </ThemeContext.Provider>
  );
}

/**
 * Hook to access the theme object from any component.
 *
 * Usage:
 * ```tsx
 * const theme = useTheme();
 * <div style={{ color: theme.colors.profit }}>+$42.50</div>
 * ```
 */
export function useTheme(): Theme {
  return useContext(ThemeContext);
}
