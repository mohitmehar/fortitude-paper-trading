import { describe, expect, it } from 'vitest';

import { alertGroup, matchesFilter, type AlertRow } from '../lib/wire/trust';

const row = (kind: string, extra: Partial<AlertRow> = {}): AlertRow => ({
  id: kind,
  kind,
  severity: 'normal',
  title: kind,
  body: '',
  at: '2026-11-17T10:00:00+05:30',
  read: false,
  held: false,
  ...extra,
});

describe("the alerts centre's Trades / Limits / System chips", () => {
  it('files each kind under one chip, and cards that need him under none of them', () => {
    expect(alertGroup(row('stop_or_target_hit'))).toBe('trades');
    expect(alertGroup(row('order_filled'))).toBe('trades');
    expect(alertGroup(row('forced_close'))).toBe('trades');
    expect(alertGroup(row('limit_or_guard_hit'))).toBe('limits');
    expect(alertGroup(row('price_feed_down'))).toBe('system');
    expect(alertGroup(row('daily_summary'))).toBe('system');
    expect(alertGroup(row('card_needs_approval'))).toBe('needs');
  });

  it('puts an unknown kind under Trades rather than hiding it', () => {
    expect(alertGroup(row('something_new'))).toBe('trades');
    expect(matchesFilter(row('something_new'), 'trades')).toBe(true);
  });

  it('keeps All, Needs you and Missed as they were', () => {
    const card = row('card_needs_approval', { held: true });
    expect(matchesFilter(card, 'all')).toBe(true);
    expect(matchesFilter(card, 'needs_action')).toBe(true);
    expect(matchesFilter(card, 'missed')).toBe(true);
    expect(matchesFilter(card, 'trades')).toBe(false);
  });
});
