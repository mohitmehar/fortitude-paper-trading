import { describe, expect, it } from 'vitest';

import {
  EXPLAINER_TERMS,
  EXPLAINERS_STORAGE_KEY,
  explain,
  explainerPlainText,
  markExplainerSeen,
  readSeenExplainers,
  type ExplainerTerm,
} from '../lib/explainers';

/**
 * The first-contact explainers (T7): one sentence from Kisa the first time he
 * meets a word on a trade. The copy is fixed and lives in one file; the only
 * numbers in it are figures the card already carries, passed in as paise.
 */

const TERMS: ExplainerTerm[] = ['leverage', 'funding', 'mark_price', 'forced_close', 'margin_mode'];

function sentences(text: string): number {
  // A sentence ends with a full stop, question or exclamation mark followed by
  // a space or the end. Decimal points ("0.01") do not count.
  return (text.match(/[.!?](?=\s|$)/g) ?? []).length;
}

describe('explainers', () => {
  it('covers exactly the five words a first trade meets', () => {
    expect([...EXPLAINER_TERMS].sort()).toEqual([...TERMS].sort());
  });

  for (const term of TERMS) {
    it(`${term}: one sentence, with or without the card's figures`, () => {
      const bare = explainerPlainText(explain(term));
      const withFigures = explainerPlainText(
        explain(term, {
          fundingPerDayPaise: '1100',
          marginPaise: '1043100',
          maxLossPaise: '50000',
        }),
      );
      for (const text of [bare, withFigures]) {
        expect(sentences(text), text).toBe(1);
        expect(text.length).toBeGreaterThan(30);
        expect(text).not.toMatch(/delta/i);
        // The margin-mode spec keeps this word off the trade card.
        expect(text).not.toMatch(/liquidat/i);
      }
    });
  }

  it('puts no rupee figure in without one from the card', () => {
    for (const term of TERMS) {
      const parts = explain(term);
      expect(parts.some((p) => 'paise' in p)).toBe(false);
      expect(explainerPlainText(parts)).not.toMatch(/₹/);
    }
  });

  it('uses the card’s own figure, as paise, where the card has one', () => {
    const funding = explain('funding', { fundingPerDayPaise: '1100' });
    expect(funding).toContainEqual({ paise: '1100' });

    const leverage = explain('leverage', { marginPaise: '1043100', maxLossPaise: '50000' });
    expect(leverage).toContainEqual({ paise: '1043100' });
    expect(leverage).toContainEqual({ paise: '50000', round: 'up' });

    const mark = explain('mark_price', { maxLossPaise: '50000' });
    expect(mark).toContainEqual({ paise: '50000', round: 'up' });

    const margin = explain('margin_mode', { marginPaise: '1043100' });
    expect(margin).toContainEqual({ paise: '1043100' });
  });

  it('never invents a figure the explainer does not use', () => {
    // A forced close's rupee distance is not on the card, so it never appears.
    const forced = explain('forced_close', {
      fundingPerDayPaise: '1100',
      marginPaise: '1043100',
      maxLossPaise: '50000',
    });
    expect(forced.some((p) => 'paise' in p)).toBe(false);
  });

  it('remembers which words he has seen, and survives bad storage', () => {
    const store = new Map<string, string>();
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    };
    expect(readSeenExplainers(storage).size).toBe(0);
    markExplainerSeen('funding', storage);
    markExplainerSeen('leverage', storage);
    expect([...readSeenExplainers(storage)].sort()).toEqual(['funding', 'leverage']);

    store.set(EXPLAINERS_STORAGE_KEY, '{not json');
    expect(readSeenExplainers(storage).size).toBe(0);
    store.set(EXPLAINERS_STORAGE_KEY, JSON.stringify(['funding', 'nonsense', 3]));
    expect([...readSeenExplainers(storage)]).toEqual(['funding']);

    const broken = {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
    };
    expect(readSeenExplainers(broken).size).toBe(0);
    expect(() => markExplainerSeen('funding', broken)).not.toThrow();
  });
});

describe('withExplainers', () => {
  it('wraps the first mention of each term and leaves the words unchanged', async () => {
    const { renderToStaticMarkup } = await import('react-dom/server');
    const { withExplainers } = await import('../components/explain-term');
    const text = 'A forced close would hit 24% below entry; funding and more funding.';
    const html = renderToStaticMarkup(<>{withExplainers(text)}</>);
    expect(html).toContain('data-term="forced_close"');
    expect(html.match(/data-term="funding"/g)?.length).toBe(1);
    expect(html.replace(/<[^>]+>/g, '')).toBe(text);
    expect(withExplainers('Contracts')).toBe('Contracts');
  });
});
