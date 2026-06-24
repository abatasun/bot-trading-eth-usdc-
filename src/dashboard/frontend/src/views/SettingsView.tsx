/**
 * Bot Settings View
 *
 * Displays bot configuration parameters and allows editing with validation.
 * - Bot selector dropdown to choose which bot to configure
 * - Fetches config via GET /api/bots/{bot_id}/config
 * - Validates inputs client-side (type, min, max) before submission
 * - Submits changes via PUT /api/bots/{bot_id}/config
 * - Shows success/error/warning (reload not confirmed) feedback
 * - Hides sensitive parameters (PRIVATE_KEY, TELEGRAM_BOT_TOKEN)
 *
 * Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.8, 9.9
 */

import { useState, useEffect, useCallback } from 'react';
import { useTheme } from '../theme';
import { api, ApiError } from '../services/api';
import type { BotInfo, ParamMeta } from '../types';

/** Sensitive parameters that should never be displayed */
const SENSITIVE_PARAMS = new Set(['PRIVATE_KEY', 'TELEGRAM_BOT_TOKEN']);

/** Feedback message types */
type FeedbackType = 'success' | 'error' | 'warning';

interface FeedbackMessage {
  type: FeedbackType;
  text: string;
}

/** Validation error for a single parameter */
interface ValidationError {
  param: string;
  message: string;
}

/**
 * Validate a single parameter value against its metadata.
 * Returns null if valid, or an error message string if invalid.
 */
function validateParam(meta: ParamMeta, value: string): string | null {
  if (meta.type === 'bool') {
    const lower = value.toLowerCase().trim();
    if (!['true', 'false', '1', '0', 'yes', 'no'].includes(lower)) {
      return 'Must be true or false';
    }
    return null;
  }

  if (meta.type === 'int') {
    const num = Number(value);
    if (value.trim() === '' || isNaN(num) || !Number.isInteger(num)) {
      return 'Must be a valid integer';
    }
    if (meta.min !== null && num < meta.min) {
      return `Must be at least ${meta.min}`;
    }
    if (meta.max !== null && num > meta.max) {
      return `Must be at most ${meta.max}`;
    }
    return null;
  }

  if (meta.type === 'float') {
    const num = Number(value);
    if (value.trim() === '' || isNaN(num)) {
      return 'Must be a valid number';
    }
    if (meta.min !== null && num < meta.min) {
      return `Must be at least ${meta.min}`;
    }
    if (meta.max !== null && num > meta.max) {
      return `Must be at most ${meta.max}`;
    }
    return null;
  }

  // type === 'str' — no validation needed beyond non-empty
  return null;
}

/**
 * Convert a string form value to the appropriate typed value based on ParamMeta.
 */
function convertValue(meta: ParamMeta, value: string): string | number | boolean {
  if (meta.type === 'bool') {
    const lower = value.toLowerCase().trim();
    return ['true', '1', 'yes'].includes(lower);
  }
  if (meta.type === 'int') {
    return parseInt(value, 10);
  }
  if (meta.type === 'float') {
    return parseFloat(value);
  }
  return value;
}

export function SettingsView() {
  const theme = useTheme();

  // State
  const [bots, setBots] = useState<BotInfo[]>([]);
  const [selectedBotId, setSelectedBotId] = useState<string>('');
  const [params, setParams] = useState<ParamMeta[]>([]);
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [validationErrors, setValidationErrors] = useState<ValidationError[]>([]);
  const [feedback, setFeedback] = useState<FeedbackMessage | null>(null);
  const [loadingBots, setLoadingBots] = useState(true);
  const [loadingConfig, setLoadingConfig] = useState(false);
  const [saving, setSaving] = useState(false);

  // Fetch bot list on mount
  useEffect(() => {
    async function fetchBots() {
      try {
        const data = await api.getBots();
        setBots(data);
        if (data.length > 0 && !selectedBotId) {
          setSelectedBotId(data[0].bot_id);
        }
      } catch (err) {
        setFeedback({
          type: 'error',
          text: err instanceof Error ? err.message : 'Failed to load bot list',
        });
      } finally {
        setLoadingBots(false);
      }
    }
    fetchBots();
  }, []);

  // Fetch config when bot selection changes
  useEffect(() => {
    if (!selectedBotId) {
      setParams([]);
      setFormValues({});
      return;
    }

    async function fetchConfig() {
      setLoadingConfig(true);
      setFeedback(null);
      setValidationErrors([]);
      try {
        const data = await api.getBotConfig(selectedBotId);
        // Filter out sensitive parameters (should already be excluded by backend, but double-check)
        const filtered = data.filter((p) => !SENSITIVE_PARAMS.has(p.name));
        setParams(filtered);
        // Initialize form values from current param values
        const values: Record<string, string> = {};
        for (const p of filtered) {
          values[p.name] = String(p.value);
        }
        setFormValues(values);
      } catch (err) {
        setParams([]);
        setFormValues({});
        if (err instanceof ApiError && err.status === 404) {
          setFeedback({ type: 'error', text: `Bot "${selectedBotId}" not found` });
        } else {
          setFeedback({
            type: 'error',
            text: err instanceof Error ? err.message : 'Failed to load configuration',
          });
        }
      } finally {
        setLoadingConfig(false);
      }
    }
    fetchConfig();
  }, [selectedBotId]);

  // Handle form value change
  const handleValueChange = useCallback((paramName: string, value: string) => {
    setFormValues((prev) => ({ ...prev, [paramName]: value }));
    // Clear validation error for this param on change
    setValidationErrors((prev) => prev.filter((e) => e.param !== paramName));
  }, []);

  // Handle form submission
  const handleSubmit = useCallback(async () => {
    if (!selectedBotId || params.length === 0) return;

    // Client-side validation
    const errors: ValidationError[] = [];
    for (const p of params) {
      const value = formValues[p.name] ?? '';
      const error = validateParam(p, value);
      if (error) {
        errors.push({ param: p.name, message: error });
      }
    }

    if (errors.length > 0) {
      setValidationErrors(errors);
      setFeedback({ type: 'error', text: `${errors.length} parameter(s) have validation errors` });
      return;
    }

    // Build update payload — only include changed values
    const payload: Record<string, string | number | boolean> = {};
    for (const p of params) {
      const currentFormValue = formValues[p.name] ?? '';
      const originalValue = String(p.value);
      if (currentFormValue !== originalValue) {
        payload[p.name] = convertValue(p, currentFormValue);
      }
    }

    if (Object.keys(payload).length === 0) {
      setFeedback({ type: 'warning', text: 'No parameters were changed' });
      return;
    }

    setSaving(true);
    setFeedback(null);
    setValidationErrors([]);

    try {
      const result = await api.updateBotConfig(selectedBotId, payload);

      if (result.warning) {
        // Reload not confirmed
        setFeedback({
          type: 'warning',
          text: `Configuration saved. ${result.warning}`,
        });
      } else {
        setFeedback({
          type: 'success',
          text: `Successfully updated ${result.updated_params.length} parameter(s)${result.reload_confirmed ? ' — bot reloaded' : ''}`,
        });
      }

      // Update local param values to reflect saved state
      setParams((prev) =>
        prev.map((p) => {
          if (p.name in payload) {
            return { ...p, value: payload[p.name] };
          }
          return p;
        })
      );
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 422 && err.details) {
          // Server-side validation errors
          const serverErrors: ValidationError[] = [];
          const details = err.details as Record<string, unknown>;
          if (Array.isArray(details.errors)) {
            for (const e of details.errors as Array<{ name?: string; reason?: string }>) {
              if (e.name && e.reason) {
                serverErrors.push({ param: e.name, message: e.reason });
              }
            }
          }
          if (serverErrors.length > 0) {
            setValidationErrors(serverErrors);
          }
          setFeedback({ type: 'error', text: err.message || 'Validation failed' });
        } else if (err.status === 403) {
          setFeedback({ type: 'error', text: 'Cannot modify sensitive parameters' });
        } else {
          setFeedback({ type: 'error', text: err.message || 'Failed to save configuration' });
        }
      } else {
        setFeedback({
          type: 'error',
          text: err instanceof Error ? err.message : 'Failed to save configuration',
        });
      }
    } finally {
      setSaving(false);
    }
  }, [selectedBotId, params, formValues]);

  // Reset form to original values
  const handleReset = useCallback(() => {
    const values: Record<string, string> = {};
    for (const p of params) {
      values[p.name] = String(p.value);
    }
    setFormValues(values);
    setValidationErrors([]);
    setFeedback(null);
  }, [params]);

  // Get feedback color
  const getFeedbackColor = (type: FeedbackType): string => {
    switch (type) {
      case 'success':
        return theme.colors.profit;
      case 'error':
        return theme.colors.loss;
      case 'warning':
        return theme.colors.warning;
    }
  };

  // Check if form has changes
  const hasChanges = params.some((p) => {
    const formVal = formValues[p.name] ?? '';
    return formVal !== String(p.value);
  });

  return (
    <div
      style={{
        padding: theme.spacing.lg,
        maxWidth: '800px',
        margin: '0 auto',
        fontFamily: theme.fonts.sans,
      }}
    >
      {/* Page Header */}
      <h2
        style={{
          margin: `0 0 ${theme.spacing.lg}`,
          fontSize: theme.fontSize.xl,
          color: theme.colors.text.primary,
          fontWeight: 600,
        }}
      >
        Bot Settings
      </h2>

      {/* Bot Selector */}
      <div
        style={{
          marginBottom: theme.spacing.lg,
          padding: theme.spacing.md,
          backgroundColor: theme.colors.surface,
          borderRadius: theme.borderRadius.md,
          border: `1px solid ${theme.colors.border}`,
        }}
      >
        <label
          htmlFor="bot-selector"
          style={{
            display: 'block',
            marginBottom: theme.spacing.xs,
            fontSize: theme.fontSize.sm,
            color: theme.colors.text.secondary,
          }}
        >
          Select Bot
        </label>
        <select
          id="bot-selector"
          value={selectedBotId}
          onChange={(e) => setSelectedBotId(e.target.value)}
          disabled={loadingBots}
          style={{
            width: '100%',
            padding: `${theme.spacing.sm} ${theme.spacing.md}`,
            backgroundColor: theme.colors.background,
            color: theme.colors.text.primary,
            border: `1px solid ${theme.colors.border}`,
            borderRadius: theme.borderRadius.sm,
            fontFamily: theme.fonts.sans,
            fontSize: theme.fontSize.md,
            cursor: loadingBots ? 'not-allowed' : 'pointer',
            outline: 'none',
          }}
          aria-label="Select a bot to configure"
        >
          {loadingBots ? (
            <option value="">Loading bots...</option>
          ) : bots.length === 0 ? (
            <option value="">No bots available</option>
          ) : (
            bots.map((bot) => (
              <option key={bot.bot_id} value={bot.bot_id}>
                {bot.name} ({bot.mode})
              </option>
            ))
          )}
        </select>
      </div>

      {/* Feedback Message */}
      {feedback && (
        <div
          role={feedback.type === 'error' ? 'alert' : 'status'}
          style={{
            marginBottom: theme.spacing.md,
            padding: `${theme.spacing.sm} ${theme.spacing.md}`,
            backgroundColor: `${getFeedbackColor(feedback.type)}15`,
            border: `1px solid ${getFeedbackColor(feedback.type)}40`,
            borderRadius: theme.borderRadius.sm,
            color: getFeedbackColor(feedback.type),
            fontSize: theme.fontSize.sm,
            fontFamily: theme.fonts.sans,
          }}
        >
          {feedback.type === 'success' && '✓ '}
          {feedback.type === 'error' && '✗ '}
          {feedback.type === 'warning' && '⚠ '}
          {feedback.text}
        </div>
      )}

      {/* Loading State */}
      {loadingConfig && (
        <div
          style={{
            padding: theme.spacing.xl,
            textAlign: 'center',
            color: theme.colors.text.secondary,
            fontSize: theme.fontSize.sm,
          }}
        >
          Loading configuration...
        </div>
      )}

      {/* Parameters Form */}
      {!loadingConfig && params.length > 0 && (
        <div
          style={{
            backgroundColor: theme.colors.surface,
            borderRadius: theme.borderRadius.md,
            border: `1px solid ${theme.colors.border}`,
            overflow: 'hidden',
          }}
        >
          {/* Form Header */}
          <div
            style={{
              padding: `${theme.spacing.sm} ${theme.spacing.md}`,
              borderBottom: `1px solid ${theme.colors.border}`,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <span
              style={{
                fontSize: theme.fontSize.sm,
                color: theme.colors.text.primary,
                fontWeight: 600,
              }}
            >
              Configuration Parameters
            </span>
            <span
              style={{
                fontSize: theme.fontSize.xs,
                color: theme.colors.text.secondary,
                fontFamily: theme.fonts.mono,
              }}
            >
              {params.length} params
            </span>
          </div>

          {/* Parameter Rows */}
          <div style={{ padding: theme.spacing.sm }}>
            {params.map((param) => {
              const error = validationErrors.find((e) => e.param === param.name);
              return (
                <ParamRow
                  key={param.name}
                  param={param}
                  value={formValues[param.name] ?? ''}
                  error={error?.message ?? null}
                  onChange={(val) => handleValueChange(param.name, val)}
                />
              );
            })}
          </div>

          {/* Form Actions */}
          <div
            style={{
              padding: `${theme.spacing.sm} ${theme.spacing.md}`,
              borderTop: `1px solid ${theme.colors.border}`,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'flex-end',
              gap: theme.spacing.sm,
            }}
          >
            <button
              onClick={handleReset}
              disabled={!hasChanges || saving}
              style={{
                padding: `${theme.spacing.xs} ${theme.spacing.md}`,
                backgroundColor: 'transparent',
                border: `1px solid ${theme.colors.border}`,
                borderRadius: theme.borderRadius.sm,
                color: theme.colors.text.secondary,
                fontFamily: theme.fonts.sans,
                fontSize: theme.fontSize.sm,
                cursor: !hasChanges || saving ? 'not-allowed' : 'pointer',
                opacity: !hasChanges || saving ? 0.5 : 1,
              }}
            >
              Reset
            </button>
            <button
              onClick={handleSubmit}
              disabled={!hasChanges || saving}
              style={{
                padding: `${theme.spacing.xs} ${theme.spacing.md}`,
                backgroundColor: hasChanges && !saving ? theme.colors.profit : theme.colors.border,
                border: 'none',
                borderRadius: theme.borderRadius.sm,
                color: theme.colors.text.primary,
                fontFamily: theme.fonts.sans,
                fontSize: theme.fontSize.sm,
                fontWeight: 600,
                cursor: !hasChanges || saving ? 'not-allowed' : 'pointer',
                opacity: !hasChanges || saving ? 0.7 : 1,
              }}
            >
              {saving ? 'Saving...' : 'Save Changes'}
            </button>
          </div>
        </div>
      )}

      {/* Empty State */}
      {!loadingConfig && params.length === 0 && selectedBotId && !feedback && (
        <div
          style={{
            padding: theme.spacing.xl,
            textAlign: 'center',
            color: theme.colors.text.secondary,
            fontSize: theme.fontSize.sm,
            backgroundColor: theme.colors.surface,
            borderRadius: theme.borderRadius.md,
            border: `1px solid ${theme.colors.border}`,
          }}
        >
          No configurable parameters for this bot
        </div>
      )}
    </div>
  );
}

/**
 * Individual parameter row component.
 */
interface ParamRowProps {
  param: ParamMeta;
  value: string;
  error: string | null;
  onChange: (value: string) => void;
}

function ParamRow({ param, value, error, onChange }: ParamRowProps) {
  const theme = useTheme();

  const inputId = `param-${param.name}`;
  const isChanged = value !== String(param.value);

  // Render appropriate input based on type
  const renderInput = () => {
    if (param.type === 'bool') {
      return (
        <select
          id={inputId}
          value={value.toLowerCase().trim()}
          onChange={(e) => onChange(e.target.value)}
          style={{
            width: '100%',
            padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
            backgroundColor: theme.colors.background,
            color: theme.colors.text.primary,
            border: `1px solid ${error ? theme.colors.loss : isChanged ? theme.colors.profit : theme.colors.border}`,
            borderRadius: theme.borderRadius.sm,
            fontFamily: theme.fonts.mono,
            fontSize: theme.fontSize.sm,
            outline: 'none',
          }}
          aria-invalid={!!error}
          aria-describedby={error ? `${inputId}-error` : undefined}
        >
          <option value="true">true</option>
          <option value="false">false</option>
        </select>
      );
    }

    return (
      <input
        id={inputId}
        type={param.type === 'int' || param.type === 'float' ? 'number' : 'text'}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        step={param.type === 'float' ? 'any' : '1'}
        min={param.min ?? undefined}
        max={param.max ?? undefined}
        style={{
          width: '100%',
          padding: `${theme.spacing.xs} ${theme.spacing.sm}`,
          backgroundColor: theme.colors.background,
          color: theme.colors.text.primary,
          border: `1px solid ${error ? theme.colors.loss : isChanged ? theme.colors.profit : theme.colors.border}`,
          borderRadius: theme.borderRadius.sm,
          fontFamily: theme.fonts.mono,
          fontSize: theme.fontSize.sm,
          outline: 'none',
          boxSizing: 'border-box',
        }}
        aria-invalid={!!error}
        aria-describedby={error ? `${inputId}-error` : `${inputId}-desc`}
      />
    );
  };

  return (
    <div
      style={{
        padding: `${theme.spacing.sm} ${theme.spacing.md}`,
        borderBottom: `1px solid ${theme.colors.border}`,
        display: 'grid',
        gridTemplateColumns: '1fr 1fr',
        gap: theme.spacing.md,
        alignItems: 'start',
      }}
    >
      {/* Left: Name, description, type/range info */}
      <div>
        <label
          htmlFor={inputId}
          style={{
            display: 'block',
            fontSize: theme.fontSize.sm,
            color: theme.colors.text.primary,
            fontFamily: theme.fonts.mono,
            fontWeight: 500,
            marginBottom: '2px',
          }}
        >
          {param.name}
          {isChanged && (
            <span
              style={{
                marginLeft: theme.spacing.xs,
                color: theme.colors.profit,
                fontSize: theme.fontSize.xs,
              }}
            >
              (modified)
            </span>
          )}
        </label>
        {param.description && (
          <p
            id={`${inputId}-desc`}
            style={{
              margin: `2px 0 4px`,
              fontSize: theme.fontSize.xs,
              color: theme.colors.text.secondary,
              fontFamily: theme.fonts.sans,
              lineHeight: 1.4,
            }}
          >
            {param.description}
          </p>
        )}
        <div
          style={{
            display: 'flex',
            gap: theme.spacing.sm,
            fontSize: theme.fontSize.xs,
            color: theme.colors.text.secondary,
            fontFamily: theme.fonts.mono,
          }}
        >
          <span>type: {param.type}</span>
          {param.min !== null && <span>min: {param.min}</span>}
          {param.max !== null && <span>max: {param.max}</span>}
          <span>default: {String(param.default)}</span>
        </div>
      </div>

      {/* Right: Input + error */}
      <div>
        {renderInput()}
        {error && (
          <p
            id={`${inputId}-error`}
            role="alert"
            style={{
              margin: `4px 0 0`,
              fontSize: theme.fontSize.xs,
              color: theme.colors.loss,
              fontFamily: theme.fonts.sans,
            }}
          >
            {error}
          </p>
        )}
      </div>
    </div>
  );
}
