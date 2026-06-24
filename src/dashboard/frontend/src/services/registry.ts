/**
 * Widget Registry — manages registration and lookup of dashboard widgets.
 *
 * Adding a new widget requires only:
 * 1. Creating the widget component file
 * 2. Calling registerWidget() with the registration entry
 *
 * No modifications to existing widgets or core rendering logic needed.
 *
 * Validates: Requirements 13.1, 13.3, 13.4
 */

import type { WidgetRegistration } from '../types';

/** Valid widget name pattern: 1–64 alphanumeric + underscore characters */
const WIDGET_NAME_PATTERN = /^[a-zA-Z0-9_]{1,64}$/;

/** Grid size constraints */
const MIN_COLUMNS = 1;
const MAX_COLUMNS = 12;
const MIN_ROWS = 1;
const MAX_ROWS = 8;

/** Internal registry store */
const registry: Map<string, WidgetRegistration> = new Map();

/**
 * Validates a widget name.
 * Must be 1–64 characters, alphanumeric and underscore only.
 */
function validateName(name: string): string | null {
  if (!name || name.length === 0) {
    return 'Widget name must not be empty';
  }
  if (name.length > 64) {
    return `Widget name must be at most 64 characters, got ${name.length}`;
  }
  if (!WIDGET_NAME_PATTERN.test(name)) {
    return 'Widget name must contain only alphanumeric characters and underscores (1–64 chars)';
  }
  return null;
}

/**
 * Validates widget default size.
 * Columns must be 1–12, rows must be 1–8.
 */
function validateSize(size: { columns: number; rows: number }): string | null {
  if (
    !Number.isInteger(size.columns) ||
    size.columns < MIN_COLUMNS ||
    size.columns > MAX_COLUMNS
  ) {
    return `columns must be an integer between ${MIN_COLUMNS} and ${MAX_COLUMNS}, got ${size.columns}`;
  }
  if (
    !Number.isInteger(size.rows) ||
    size.rows < MIN_ROWS ||
    size.rows > MAX_ROWS
  ) {
    return `rows must be an integer between ${MIN_ROWS} and ${MAX_ROWS}, got ${size.rows}`;
  }
  return null;
}

/**
 * Register a widget in the dashboard registry.
 *
 * @throws Error if validation fails (invalid name, size out of range, or duplicate name)
 */
export function registerWidget(registration: WidgetRegistration): void {
  const nameError = validateName(registration.name);
  if (nameError) {
    throw new Error(`Invalid widget registration: ${nameError}`);
  }

  const sizeError = validateSize(registration.defaultSize);
  if (sizeError) {
    throw new Error(`Invalid widget registration for "${registration.name}": ${sizeError}`);
  }

  if (registry.has(registration.name)) {
    throw new Error(`Widget "${registration.name}" is already registered`);
  }

  registry.set(registration.name, registration);
}

/**
 * Get a registered widget by name.
 *
 * @returns The widget registration, or undefined if not found.
 */
export function getWidget(name: string): WidgetRegistration | undefined {
  return registry.get(name);
}

/**
 * Get all registered widgets.
 *
 * @returns Array of all widget registrations.
 */
export function getAllWidgets(): WidgetRegistration[] {
  return Array.from(registry.values());
}

/**
 * Clear all registered widgets. Useful for testing.
 */
export function clearRegistry(): void {
  registry.clear();
}
