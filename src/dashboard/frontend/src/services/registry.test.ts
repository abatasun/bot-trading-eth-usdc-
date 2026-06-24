/**
 * Tests for Widget Registry service.
 *
 * Validates: Requirements 13.1, 13.3, 13.4
 *
 * @vitest-environment node
 */

import { describe, it, expect, beforeEach } from 'vitest';
import {
  registerWidget,
  getWidget,
  getAllWidgets,
  clearRegistry,
} from './registry';
import type { WidgetRegistration } from '../types';

// Helper to create a valid registration
function makeRegistration(overrides: Partial<WidgetRegistration> = {}): WidgetRegistration {
  return {
    name: 'test_widget',
    component: (() => null) as unknown as React.FC,
    defaultSize: { columns: 6, rows: 4 },
    dataDependencies: ['price'],
    ...overrides,
  };
}

describe('Widget Registry', () => {
  beforeEach(() => {
    clearRegistry();
  });

  describe('registerWidget', () => {
    it('registers a valid widget', () => {
      const reg = makeRegistration();
      registerWidget(reg);
      expect(getWidget('test_widget')).toBe(reg);
    });

    it('registers multiple widgets', () => {
      registerWidget(makeRegistration({ name: 'widget_a' }));
      registerWidget(makeRegistration({ name: 'widget_b' }));
      registerWidget(makeRegistration({ name: 'widget_c' }));
      expect(getAllWidgets()).toHaveLength(3);
    });

    it('accepts name with exactly 1 character', () => {
      const reg = makeRegistration({ name: 'a' });
      registerWidget(reg);
      expect(getWidget('a')).toBe(reg);
    });

    it('accepts name with exactly 64 characters', () => {
      const name = 'a'.repeat(64);
      const reg = makeRegistration({ name });
      registerWidget(reg);
      expect(getWidget(name)).toBe(reg);
    });

    it('accepts name with alphanumeric and underscore', () => {
      const reg = makeRegistration({ name: 'My_Widget_123' });
      registerWidget(reg);
      expect(getWidget('My_Widget_123')).toBe(reg);
    });

    it('accepts columns at minimum (1)', () => {
      const reg = makeRegistration({ defaultSize: { columns: 1, rows: 1 } });
      registerWidget(reg);
      expect(getWidget('test_widget')).toBe(reg);
    });

    it('accepts columns at maximum (12)', () => {
      const reg = makeRegistration({ defaultSize: { columns: 12, rows: 1 } });
      registerWidget(reg);
      expect(getWidget('test_widget')).toBe(reg);
    });

    it('accepts rows at minimum (1)', () => {
      const reg = makeRegistration({ defaultSize: { columns: 1, rows: 1 } });
      registerWidget(reg);
      expect(getWidget('test_widget')).toBe(reg);
    });

    it('accepts rows at maximum (8)', () => {
      const reg = makeRegistration({ defaultSize: { columns: 1, rows: 8 } });
      registerWidget(reg);
      expect(getWidget('test_widget')).toBe(reg);
    });

    it('throws on empty name', () => {
      expect(() => registerWidget(makeRegistration({ name: '' }))).toThrow(
        /must not be empty/
      );
    });

    it('throws on name longer than 64 characters', () => {
      expect(() =>
        registerWidget(makeRegistration({ name: 'a'.repeat(65) }))
      ).toThrow(/at most 64 characters/);
    });

    it('throws on name with invalid characters (spaces)', () => {
      expect(() =>
        registerWidget(makeRegistration({ name: 'my widget' }))
      ).toThrow(/alphanumeric/);
    });

    it('throws on name with invalid characters (dashes)', () => {
      expect(() =>
        registerWidget(makeRegistration({ name: 'my-widget' }))
      ).toThrow(/alphanumeric/);
    });

    it('throws on name with special characters', () => {
      expect(() =>
        registerWidget(makeRegistration({ name: 'widget@1' }))
      ).toThrow(/alphanumeric/);
    });

    it('throws on columns less than 1', () => {
      expect(() =>
        registerWidget(makeRegistration({ defaultSize: { columns: 0, rows: 4 } }))
      ).toThrow(/columns must be an integer between 1 and 12/);
    });

    it('throws on columns greater than 12', () => {
      expect(() =>
        registerWidget(makeRegistration({ defaultSize: { columns: 13, rows: 4 } }))
      ).toThrow(/columns must be an integer between 1 and 12/);
    });

    it('throws on rows less than 1', () => {
      expect(() =>
        registerWidget(makeRegistration({ defaultSize: { columns: 6, rows: 0 } }))
      ).toThrow(/rows must be an integer between 1 and 8/);
    });

    it('throws on rows greater than 8', () => {
      expect(() =>
        registerWidget(makeRegistration({ defaultSize: { columns: 6, rows: 9 } }))
      ).toThrow(/rows must be an integer between 1 and 8/);
    });

    it('throws on non-integer columns', () => {
      expect(() =>
        registerWidget(makeRegistration({ defaultSize: { columns: 3.5, rows: 4 } }))
      ).toThrow(/columns must be an integer/);
    });

    it('throws on non-integer rows', () => {
      expect(() =>
        registerWidget(makeRegistration({ defaultSize: { columns: 6, rows: 2.5 } }))
      ).toThrow(/rows must be an integer/);
    });

    it('throws on duplicate widget name', () => {
      registerWidget(makeRegistration({ name: 'unique_widget' }));
      expect(() =>
        registerWidget(makeRegistration({ name: 'unique_widget' }))
      ).toThrow(/already registered/);
    });
  });

  describe('getWidget', () => {
    it('returns undefined for unregistered widget', () => {
      expect(getWidget('nonexistent')).toBeUndefined();
    });

    it('returns the correct widget by name', () => {
      const reg = makeRegistration({ name: 'my_widget' });
      registerWidget(reg);
      expect(getWidget('my_widget')).toBe(reg);
    });
  });

  describe('getAllWidgets', () => {
    it('returns empty array when no widgets registered', () => {
      expect(getAllWidgets()).toEqual([]);
    });

    it('returns all registered widgets', () => {
      registerWidget(makeRegistration({ name: 'w1' }));
      registerWidget(makeRegistration({ name: 'w2' }));
      const all = getAllWidgets();
      expect(all).toHaveLength(2);
      expect(all.map((w) => w.name)).toContain('w1');
      expect(all.map((w) => w.name)).toContain('w2');
    });
  });

  describe('clearRegistry', () => {
    it('removes all registered widgets', () => {
      registerWidget(makeRegistration({ name: 'w1' }));
      registerWidget(makeRegistration({ name: 'w2' }));
      clearRegistry();
      expect(getAllWidgets()).toEqual([]);
      expect(getWidget('w1')).toBeUndefined();
    });
  });
});
