import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { StrategyCardView } from '../components/marketplace/strategy-card-view';
import { WorstBeforeBest } from '../components/marketplace/worst-before-best';
import {
  marketplace,
  marketplaceOrder,
  strategyCard,
  switchOnDefaults,
  visibleSlugs,
} from '../lib/fixtures/marketplace';
import {
  decodeMarketplace,
  decodeStrategyCard,
  decodeSwitchOnDefaults,
  decodeSwitchOnPreview,
} from '../lib/api/decode/marketplace';
import { switchOnPreview } from '../lib/server/switch-on';
import {
  marketplaceDocument,
  strategyCardDocument,
  switchOnDefaultsDocument,
  switchOnPreviewDocument,
} from '../lib/server/wire/marketplace';
import type { StrategyRow } from '../lib/wire/marketplace';

/**
 * S17–S19: the marketplace, the strategy card and switch-on.
 *
 * The three things worth a test are the three that are easy to get wrong and
 * hard to see: the **order** (never by return), the **order of the figures**
 * (worst before best) and the **gate block** (a strategy that did not pass
 * cannot be switched on, through the screen or the endpoint).
 */

const row = (over: Partial<StrategyRow>): StrategyRow => ({
  slug: 'x',
  name: 'X',
  instrument: 'Gold',
  status: 'Listed',
  statusLabel: 'Listed',
  version: 1,
  worstMonthPaise: '-100000',
  deepestFallPaise: '200000',
  returnPaise: '300000',
  robustnessLine: '1 in 5 resamples of the trades ended in a loss',
  trades: 40,
  robustnessBps: 8000,
  ...over,
});

describe('the marketplace order (M1)', () => {
  it('puts a high-return, low-robustness strategy below a lower-return, high-robustness one', () => {
    const fat = row({
      slug: 'fat',
      name: 'Fat return',
      returnPaise: '9900000',
      robustnessBps: 5100,
    });
    const solid = row({ slug: 'solid', name: 'Solid', returnPaise: '100000', robustnessBps: 9200 });
    expect(marketplaceOrder([fat, solid]).map((r) => r.slug)).toEqual(['solid', 'fat']);
  });

  it('breaks a robustness tie on the smaller deepest fall, then on name', () => {
    const deep = row({ slug: 'deep', name: 'A deep', deepestFallPaise: '900000' });
    const shallow = row({ slug: 'shallow', name: 'Z shallow', deepestFallPaise: '90000' });
    const alsoShallow = row({ slug: 'also', name: 'B shallow', deepestFallPaise: '90000' });
    expect(marketplaceOrder([deep, shallow, alsoShallow]).map((r) => r.slug)).toEqual([
      'also',
      'shallow',
      'deep',
    ]);
  });

  it('serves the real list in that order, with the largest return not first', () => {
    const { strategies } = marketplace();
    const returns = strategies.map((s) => BigInt(s.returnPaise));
    const biggest = returns.indexOf(returns.reduce((a, b) => (b > a ? b : a)));
    expect(biggest).toBeGreaterThan(0);
    expect(strategies.map((s) => s.robustnessBps)).toEqual(
      [...strategies.map((s) => s.robustnessBps)].sort((a, b) => b - a),
    );
  });

  it('shows Paper, Listed and Watch and hides Candidate and Retired (D5)', () => {
    const statuses = new Set(marketplace().strategies.map((s) => s.status));
    expect(statuses.has('Paper')).toBe(true);
    expect(statuses.has('Listed')).toBe(true);
    expect(statuses.has('Candidate')).toBe(false);
    expect(visibleSlugs()).not.toContain('oil-breakout');
  });
});

describe('the figures (rule 5)', () => {
  it('renders worst month, then deepest fall, then the return, in that order', () => {
    const html = renderToStaticMarkup(
      <WorstBeforeBest worstMonthPaise="-1000" deepestFallPaise="-2000" returnPaise="3000" />,
    );
    expect(html.indexOf('Worst month')).toBeLessThan(html.indexOf('Deepest fall'));
    expect(html.indexOf('Deepest fall')).toBeLessThan(html.indexOf('Return after fees'));
  });

  it('keeps that order on the strategy card too, on phone and desktop markup alike', () => {
    const card = strategyCard('gold-trend');
    expect(card).toBeDefined();
    const html = renderToStaticMarkup(<StrategyCardView card={card!} />);
    expect(html.indexOf('Worst month')).toBeLessThan(html.indexOf('Deepest fall'));
    expect(html.indexOf('Deepest fall')).toBeLessThan(html.indexOf('what it made after fees'));
  });

  it('shows the robustness line in counts and the fixed line about past results', () => {
    const card = strategyCard('gold-trend')!;
    const html = renderToStaticMarkup(<StrategyCardView card={card} />);
    expect(html).toContain('1 in 5 resamples of the trades ended in a loss');
    expect(html).toContain('Past results with costs included. They are not a forecast.');
    expect(html).toContain('Replicates:');
    // Every rule is visible with its source (principle 17).
    for (const rule of card.rules) expect(html).toContain(rule.text);
  });
});

describe('forbidden words (M2)', () => {
  const FORBIDDEN = /\b(best|recommended|top|guaranteed)\b/i;

  it('appear nowhere on a card, for any strategy, passing or not', () => {
    for (const slug of visibleSlugs()) {
      const html = renderToStaticMarkup(<StrategyCardView card={strategyCard(slug)!} />);
      const text = html.replace(/<[^>]*>/g, ' ');
      expect(text).not.toMatch(FORBIDDEN);
    }
  });
});

describe('listing status and the paper stage (D5)', () => {
  it('says "Paper, day N of 14" and that the forward check is not finished', () => {
    const card = strategyCard('gold-trend')!;
    expect(card.statusLabel).toBe('Paper, day 6 of 14');
    expect(card.paperNote).toBe('The 14-day forward check is not finished.');
    const html = renderToStaticMarkup(<StrategyCardView card={card} />);
    expect(html).toContain('Paper, day 6 of 14');
    expect(html).toContain('The 14-day forward check is not finished.');
    // D5: he can still switch it on, because every trade here is paper.
    expect(card.canSwitchOn).toBe(true);
  });

  it('names the failed test and hides Switch on when the gate did not pass', () => {
    const card = strategyCard('silver-reversion')!;
    expect(card.canSwitchOn).toBe(false);
    const html = renderToStaticMarkup(<StrategyCardView card={card} />);
    expect(html).toContain('Did not pass: Not positive once costs are doubled');
    expect(html).not.toContain('>Switch on<');
  });
});

describe('switch-on (M3, K4)', () => {
  it('starts from the server figures, with both choices on offer', () => {
    const defaults = switchOnDefaults('gold-trend')!;
    expect(defaults.automaticUnlocked).toBe(true);
    expect(defaults.perTradePaise).toBe(defaults.perTradeCapPaise);
    expect(defaults.worstDayPaise).toBe(defaults.dailyLossPaise);
  });

  it('works out every ceiling from the budget he typed', () => {
    const result = switchOnPreview('gold-trend', { budgetRupees: '20000' });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.preview.perTradeCapPaise).toBe('40000'); // 2% of ₹20,000
    expect(result.preview.dailyLossCapPaise).toBe('100000'); // 5%
    expect(result.preview.totalLossPaise).toBe('300000'); // 15%
    expect(result.preview.worstDayPaise).toBe(result.preview.dailyLossPaise);
    expect(result.preview.allowed).toBe(true);
  });

  it('refuses a limit above its K1 ceiling, with one sentence', () => {
    const over = switchOnPreview('gold-trend', {
      budgetRupees: '10000',
      perTradeRupees: '900',
    });
    expect(over.ok).toBe(true);
    if (!over.ok) return;
    expect(over.preview.allowed).toBe(false);
    expect(over.preview.blockReason).toBe('Most you lose on a trade is 2% of the budget.');
  });

  it('refuses a budget larger than his free money', () => {
    const big = switchOnPreview('gold-trend', { budgetRupees: '900000' });
    expect(big.ok && big.preview.blockReason).toBe('That budget is more than your free money.');
  });

  it('prices either choice and answers with the one he made (D14)', () => {
    for (const approval of ['confirm_each', 'automatic'] as const) {
      const priced = switchOnPreview('gold-trend', { approval });
      expect(priced.ok && priced.preview.approval).toBe(approval);
      expect(priced.ok && priced.preview.allowed).toBe(true);
    }
  });

  it('refuses a strategy that did not pass the gate (PRD test 9, the api half)', () => {
    const blocked = switchOnPreview('silver-reversion', {});
    expect(blocked.ok).toBe(false);
    if (blocked.ok) return;
    expect(blocked.status).toBe(409);
    expect(blocked.error).toBe('New switch-ons are paused while the desk watches this strategy.');
  });

  it('is a 404 for a strategy no trader can see', () => {
    const hidden = switchOnPreview('oil-breakout', {});
    expect(hidden.ok).toBe(false);
    if (hidden.ok) return;
    expect(hidden.status).toBe(404);
  });
});

/**
 * The boundary, both ways.
 *
 * `lib/server/wire/marketplace.ts` encodes the fixture into the api's shape and
 * `lib/api/decode/marketplace.ts` reads it back. Checking the round trip is
 * what makes a renamed field a failing test rather than an `undefined` on a
 * screen: one side alone would still agree with itself.
 */
describe('the marketplace boundary', () => {
  it('comes back the same through encode and decode', () => {
    const decoded = decodeMarketplace(marketplaceDocument());
    expect(decoded.strategies).toHaveLength(marketplace().strategies.length);
    for (const [i, row] of decoded.strategies.entries()) {
      expect(row).toEqual({ ...marketplace().strategies[i]!, blockedReason: undefined });
    }
  });

  it('keeps the server’s order through the boundary', () => {
    const decoded = decodeMarketplace(marketplaceDocument()).strategies.map((s) => s.slug);
    expect(decoded).toEqual(marketplace().strategies.map((s) => s.slug));
    // And it is not the order sorting by return would give.
    const byReturn = [...marketplace().strategies]
      .sort((a, b) => Number(b.returnPaise) - Number(a.returnPaise))
      .map((s) => s.slug);
    expect(decoded).not.toEqual(byReturn);
  });

  it('round-trips a strategy card, curve and all', () => {
    for (const slug of visibleSlugs()) {
      expect(decodeStrategyCard(strategyCardDocument(slug))).toEqual(strategyCard(slug));
    }
  });

  it('round-trips the switch-on defaults, including the automatic note', () => {
    for (const slug of visibleSlugs()) {
      expect(decodeSwitchOnDefaults(switchOnDefaultsDocument(slug))).toEqual(
        switchOnDefaults(slug),
      );
    }
  });

  it('turns every rupee figure into an integer on the wire and a string on the screen', () => {
    const wire = marketplaceDocument() as { strategies: { worst_month_paise: unknown }[] };
    expect(typeof wire.strategies[0]!.worst_month_paise).toBe('number');
    expect(typeof decodeMarketplace(wire).strategies[0]!.worstMonthPaise).toBe('string');
  });

  it('says no to a limit above its K1 ceiling the way the api does', () => {
    // `strategies.switch_on` answers 200 with `allowed: false` and one
    // `block_reason` while he is still typing, and only raises 409 once he
    // confirms. The screen shows the sentence; it does not work the cap out.
    const listed = marketplace().strategies.find((s) => s.status === 'Listed')!;
    const defaults = switchOnDefaults(listed.slug)!;
    const budgetRupees = defaults.budgetPaise.slice(0, -2);
    // 2% of the budget is the ceiling, so a tenth of it is well over.
    const perTradeRupees = String(Math.round(Number(budgetRupees) / 10));
    const priced = switchOnPreviewDocument(listed.slug, { budgetRupees, perTradeRupees });
    expect(priced.status).toBe(200);
    const decoded = decodeSwitchOnPreview(priced.body);
    expect(decoded.allowed).toBe(false);
    expect(decoded.blockReason).toContain('2% of the budget');
  });

  it('refuses a strategy whose gate did not pass, with a status', () => {
    const watched = marketplace().strategies.find((s) => s.status === 'Watch');
    expect(watched).toBeDefined();
    const refused = switchOnPreviewDocument(watched!.slug, { budgetRupees: '25000' });
    expect(refused.status).toBe(409);
    expect(refused.body).toHaveProperty('detail');
  });

  it('reads a preview without the automatic fields as "unchanged"', () => {
    const priced = switchOnPreviewDocument('gold-trend', { budgetRupees: '25000' });
    expect(priced.status).toBe(200);
    expect(priced.body).not.toHaveProperty('automatic_unlocked');
    const decoded = decodeSwitchOnPreview(priced.body);
    expect(decoded.automaticUnlocked).toBe(false);
    expect(decoded.automaticNote).toBeUndefined();
    expect(decoded.approval).toBe('confirm_each');
  });
});

describe('the two strategy lists and the backtested-only flag', () => {
  const row = (marketplaceDocument() as { strategies: Record<string, unknown>[] }).strategies[0]!;
  const decode = (extra: Record<string, unknown>) =>
    decodeMarketplace({ strategies: [{ ...row, ...extra }] }).strategies[0]!;

  it('reads the section and the flag when the api sends them', () => {
    expect(decode({ section: 'A', backtested_only: true })).toMatchObject({
      section: 'bots',
      backtestedOnly: true,
    });
    expect(decode({ section: 'desk', quality_checked: false })).toMatchObject({
      section: 'desk',
      backtestedOnly: true,
    });
  });

  it('leaves a strategy unsectioned and unflagged when the api sends neither', () => {
    const s = decode({ slug: 'not-a-launch-slug' });
    expect(s.section).toBeUndefined();
    expect(s.backtestedOnly).toBeUndefined();
    expect(decode({ slug: 'x', section: 'other', quality_checked: true }).section).toBeUndefined();
    expect(decode({ slug: 'x', quality_checked: true }).backtestedOnly).toBeUndefined();
  });

  it('places the eight launch strategies by slug while the api sends no section', () => {
    expect(decode({ slug: 'gold-ema-trend' }).section).toBe('bots');
    expect(decode({ slug: 'apple-overnight' }).section).toBe('desk');
  });
});
