import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

import { FeedbackForm } from '../components/feedback/feedback-form';
import { TightenLimit } from '../components/limits/tighten-limit';
import { decodeResetPreview, decodeTightened } from '../lib/api/decode/actions';
import { decodeFeedbackPage } from '../lib/api/decode/feedback';
import { decodeLimits } from '../lib/api/decode/trust';
import { WireError } from '../lib/api/wire';
import { limitsDocument } from '../lib/server/wire/trust';

/**
 * Tightening a limit, the feedback form and the staff list: what the screens
 * accept from the api, and what they refuse to show as done.
 */

describe('tightening a limit (PUT /v1/limits)', () => {
  const answer = {
    limit: 'per_trade',
    name: 'The most you can lose on one trade',
    old: 50_000,
    new: 30_000,
    money: true,
    version: 2,
    signed_at: '2026-11-19T13:10:00+00:00',
    message: 'The most you can lose on one trade is now ₹300, from ₹500.',
  };

  it('reads the server’s answer in its own figures', () => {
    expect(decodeTightened(answer)).toEqual({
      limit: 'per_trade',
      old: '50000',
      new: '30000',
      money: true,
      version: 2,
      signedAt: '2026-11-19T13:10:00+00:00',
      message: answer.message,
    });
  });

  it('never shows as done an answer that is not tighter', () => {
    expect(decodeTightened({ ...answer, new: 50_000 })).toBeNull();
    expect(decodeTightened({ ...answer, new: 60_000 })).toBeNull();
    expect(decodeTightened({ ...answer, limit: 'leverage' })).toBeNull();
    expect(decodeTightened({ ...answer, new: 300.5 })).toBeNull();
  });

  it('offers only the limits the api says can tighten, and only downward', () => {
    const limits = decodeLimits(limitsDocument()).accountLimits;
    const html = renderToStaticMarkup(<TightenLimit limits={limits} />);
    expect(html).toContain('<option value="per_trade"');
    expect(html).toContain('<option value="open"');
    expect(html).not.toContain('<option value="total"');
    expect(html).not.toContain('<option value="account_day"');
    // Starts at the limit he has now, so nothing is armed until he drags it down.
    expect(html).toMatch(/max="500"[^>]*value="500"/);
    expect(html).toContain('disabled=""');
    expect(html).not.toMatch(/slide to/i);
  });

  it('says so when nothing can go any lower', () => {
    const limits = decodeLimits(limitsDocument()).accountLimits.map((l) => ({
      ...l,
      tightenable: false,
    }));
    expect(renderToStaticMarkup(<TightenLimit limits={limits} />)).toContain(
      'already as tight as it goes',
    );
  });
});

describe('starting again', () => {
  it('carries what the per-trade limit becomes on the new amount', () => {
    const preview = decodeResetPreview({
      needs_confirm: true,
      needs_position_confirm: false,
      message: 'Resetting restores your paper account to the amount you chose.',
      new_paise: 10_000_000,
      open_positions: [],
      result_paise: 0,
      per_trade_after_paise: 200_000,
    });
    expect(preview?.perTradeAfterPaise).toBe('200000');
  });
});

describe('feedback (POST /v1/feedback, GET /v1/admin/feedback)', () => {
  it('offers the page he came from only when there is one, and never ticks contact for him', () => {
    const plain = renderToStaticMarkup(<FeedbackForm screen="settings" />);
    expect(plain).not.toContain('which screen I came from');
    expect(plain).toContain('You can email me about this');
    expect(plain).not.toMatch(/type="checkbox"[^>]*checked=""/);
    const from = renderToStaticMarkup(<FeedbackForm screen="feedback" fromPath="/positions" />);
    expect(from).toContain('Tell us which screen I came from');
    expect(from).toContain('/positions');
  });

  it('reads the staff list, contact details only where the trader allowed them', () => {
    const page = decodeFeedbackPage({
      items: [
        {
          id: 'a',
          user_id: 'u1',
          message: 'The stop moved?',
          screen: 'positions',
          path: '/positions',
          contact_ok: true,
          name: 'Ravi',
          email: 'ravi@example.com',
          created_at: '2026-11-19T13:10:00+00:00',
        },
      ],
      total: 3,
      next_offset: 1,
    });
    expect(page.items[0]?.email).toBe('ravi@example.com');
    expect(page.nextOffset).toBe(1);
    expect(() => decodeFeedbackPage({ items: [], total: '3', next_offset: null })).toThrow(
      WireError,
    );
  });
});
