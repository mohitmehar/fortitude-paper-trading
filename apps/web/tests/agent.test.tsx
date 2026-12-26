import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { ActivityFeed } from '../components/agent/activity-feed';
import { EventCardView } from '../components/agent/event-card-view';
import { MandateForm } from '../components/agent/mandate-form';
import { activity, eventCard, mandateDefaults } from '../lib/fixtures/agent';

/**
 * S22–S24: the mandate, the event card and the activity feed.
 *
 * The test that matters most is the one about something that is **not** there.
 * Q18 holds agent-originated trades at confirm-each for the whole beta, so no
 * screen, type or fixture in this flow may offer automatic — and a later edit
 * that reinstates it should fail the build rather than ship.
 */

const NOW = new Date('2026-11-17T06:00:00Z');

const AGENT_SOURCES = [
  'components/agent/mandate-form.tsx',
  'components/agent/event-card-view.tsx',
  'components/agent/activity-feed.tsx',
  'lib/fixtures/agent.ts',
  'lib/wire/agent.ts',
  'lib/api/decode/agent.ts',
  'components/agent/current-mandate.tsx',
  'components/agent/proposal-card.tsx',
  'components/agent/agent-view.tsx',
  'components/agent/coming-up.tsx',
  'components/agent/feed-rows.tsx',
  'components/agent/bits.tsx',
  'lib/agent-calendar.ts',
  'app/(app)/agent/page.tsx',
  'app/(app)/agent/activity/page.tsx',
  'app/(app)/agent/events/[id]/page.tsx',
];

describe('Q18: the agent is confirm-each for the whole beta', () => {
  it('offers no automatic control on the mandate screen', () => {
    const html = renderToStaticMarkup(
      <MandateForm defaults={mandateDefaults()} events={[]} now={NOW} onSigned={() => undefined} />,
    );
    expect(html).not.toContain('value="automatic"');
    expect(html).not.toMatch(/places them itself/i);
    expect(html).toContain('You confirm each one');
  });

  it('says why, in his words, before he signs', () => {
    const html = renderToStaticMarkup(
      <MandateForm defaults={mandateDefaults()} events={[]} now={NOW} onSigned={() => undefined} />,
    );
    expect(html).toContain('for the whole beta');
    expect(html).toContain('It never places');
  });

  it('has no approval field in the mandate the server sends', () => {
    expect(Object.keys(mandateDefaults())).not.toContain('approval');
    expect(Object.keys(mandateDefaults())).not.toContain('automaticUnlocked');
  });

  it('leaves no automatic toggle anywhere in the agent flow', () => {
    const root = resolve(__dirname, '..');
    const offences: string[] = [];
    for (const file of AGENT_SOURCES) {
      const source = readFileSync(join(root, file), 'utf8');
      source.split('\n').forEach((line, index) => {
        // Comments may discuss automatic; code may not offer it.
        const code = line.replace(/\/\/.*$/, '').replace(/^\s*\*.*$/, '');
        if (/'automatic'|"automatic"|automaticUnlocked/.test(code)) {
          offences.push(`${file}:${index + 1}`);
        }
      });
    }
    expect(offences).toEqual([]);
  });

  it('tells him what the agent cannot do, including taking instructions', () => {
    const defaults = mandateDefaults();
    expect(defaults.cannotDo.join(' ')).toContain('cannot place an order');
    expect(defaults.cannotDo.join(' ')).toContain('cannot take instructions');
  });
});

describe('the proposal carries no money (A3)', () => {
  it('has no size, leverage or paise field on the proposal itself', () => {
    const proposal = eventCard('cpi-dec')?.proposal;
    expect(proposal).toBeDefined();
    const keys = Object.keys(proposal!);
    expect(keys.some((k) => /paise|size|leverage|contracts/i.test(k))).toBe(false);
    // What it does carry: words, and a condition code can check.
    expect(proposal!.thesis.length).toBeLessThanOrEqual(160);
    expect(proposal!.invalidationKind).toBe('price_cross');
  });

  it('always has a stop and an invalidation, or it is not a proposal', () => {
    const event = eventCard('cpi-dec')!;
    expect(event.proposal!.invalidation).not.toBe('');
    expect(event.details?.some((d) => d.key === 'Stop')).toBe(true);
    expect(event.details?.some((d) => d.key === 'Wrong if')).toBe(true);
  });
});

describe('the event card (A3)', () => {
  it('shows the outcomes in words with no odds, and a rupee impact for each', () => {
    const event = eventCard('cpi-dec')!;
    const html = renderToStaticMarkup(<EventCardView event={event} />);
    expect(html).toContain('No odds on these');
    expect(html).not.toMatch(/\b\d{1,3}% (?:chance|likely|probability)\b/i);
    expect(html).toContain('₹320'); // -32,000 paise, at the typical past move
    expect(html).toContain('Wrong if:');
  });

  it('puts the agent’s thesis behind an amber confirm, so the slide waits', () => {
    const html = renderToStaticMarkup(<EventCardView event={eventCard('cpi-dec')!} />);
    expect(html).toContain('Tap to confirm');
    expect(html).toContain('Slide to place');
    expect(html).toContain('disabled');
  });

  it('says "Nothing to do" plainly, and "too few past events" when that is true', () => {
    const event = eventCard('eia-weekly')!;
    expect(event.proposal).toBeNull();
    expect(event.pastMovesTooFew).toBe(true);
    const html = renderToStaticMarkup(<EventCardView event={event} />);
    expect(html).toContain('Nothing to do');
    expect(html).toContain('Too few past events');
    expect(html).not.toContain('Slide to place');
  });

  it('says when an instruction was found in an input and ignored', () => {
    const html = renderToStaticMarkup(<EventCardView event={eventCard('eia-weekly')!} />);
    expect(html).toContain('contained an instruction');
    expect(html).toContain('ignored');
  });

  it('puts a source and a time on every wallet figure (A7)', () => {
    for (const wallet of eventCard('cpi-dec')!.wallets) {
      expect(wallet.source).not.toBe('');
      expect(wallet.at).not.toBe('');
    }
  });
});

describe('the activity feed (A5)', () => {
  it('shows proposals, rejections with their reason, trades and the collapsed checks', () => {
    const feed = activity(null);
    const kinds = feed.rows.map((r) => r.kind);
    expect(kinds).toContain('proposed');
    expect(kinds).toContain('rejected');
    expect(kinds).toContain('placed');
    expect(kinds).toContain('noop');
    const blocked = feed.rows.find((r) => r.kind === 'rejected');
    expect(blocked?.text).toContain('Blocked:');
    expect(feed.rows.find((r) => r.kind === 'noop')?.count).toBe(14);
  });

  it('filters to blocks, and keeps the reason on each', () => {
    const blocks = activity('blocks');
    expect(blocks.rows.every((r) => r.kind === 'rejected')).toBe(true);
    expect(blocks.rows.length).toBeGreaterThan(0);
  });

  it('links a placed trade to "Why did this happen", and approves nothing', () => {
    const html = renderToStaticMarkup(<ActivityFeed feed={activity(null)} filter="all" />);
    expect(html).toContain('Why did this happen');
    expect(html).toContain('/orders/FT-1209-0031/why');
    expect(html).not.toContain('Slide to');
  });

  it('has something to say when there is nothing to show', () => {
    expect(activity(null).emptyNote).toBe('Waiting for the next event.');
  });
});
