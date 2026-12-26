/**
 * First-contact explainers (T7): the words a first trade meets, each said by
 * Kisa in one sentence the first time he taps it. The word is drawn with a
 * dotted underline until he has seen it once (stored per browser).
 *
 * **The copy lives here and nowhere else.** The owner signed off on fixed copy
 * with no further review, so change it here and the tests hold the shape: one
 * sentence, no venue name, no "liquidation".
 *
 * Rupees appear only where the card already carries the figure. A figure comes
 * in as integer paise and goes out as a `{ paise }` part, so the screen renders
 * it with `<MoneyText/>` like every other rupee; nothing here works a rupee out.
 * The forced close's rupee distance is not on the card, so that explainer never
 * names one.
 */

import { formatRupees } from '@fortitude/ui';

export const EXPLAINER_TERMS = [
  'leverage',
  'funding',
  'mark_price',
  'forced_close',
  'margin_mode',
] as const;

export type ExplainerTerm = (typeof EXPLAINER_TERMS)[number];

/** The card's own figures, integer paise as strings. Any may be missing. */
export interface ExplainerFigures {
  fundingPerDayPaise?: string;
  marginPaise?: string;
  maxLossPaise?: string;
}

/** Words, or a rupee figure the screen renders with `<MoneyText/>`. */
export type ExplainerPart = { text: string } | { paise: string; round?: 'up' };

const t = (text: string): ExplainerPart => ({ text });
const PAISE = /^\d+$/;
const has = (paise: string | undefined): paise is string =>
  paise !== undefined && PAISE.test(paise);

export function explain(term: ExplainerTerm, figures: ExplainerFigures = {}): ExplainerPart[] {
  const { fundingPerDayPaise: funding, marginPaise: margin, maxLossPaise: loss } = figures;
  switch (term) {
    case 'leverage':
      return has(margin) && has(loss)
        ? [
            t('Leverage lets '),
            { paise: margin },
            t(' of yours hold this trade; it does not change what you lose at the stop ('),
            { paise: loss, round: 'up' },
            t('), only how close a forced close sits.'),
          ]
        : [
            t(
              'Leverage lets a little of your money hold a bigger trade; it does not change what you lose at the stop, only how close a forced close sits.',
            ),
          ];
    case 'funding':
      return has(funding)
        ? [
            t(
              'Funding is a small fee that holders of one side pay the other every 8 hours, about ',
            ),
            { paise: funding },
            t(' a day for this trade, and some days it pays you.'),
          ]
        : [
            t(
              'Funding is a small fee that holders of one side pay the other every 8 hours, and some days it pays you.',
            ),
          ];
    case 'mark_price':
      return has(loss)
        ? [
            t(
              'The mark price is a fair price worked out from several sources, so one odd trade cannot set off your stop, and at the stop you lose ',
            ),
            { paise: loss, round: 'up' },
            t(' either way.'),
          ]
        : [
            t(
              'The mark price is a fair price worked out from several sources, so one odd trade cannot set off your stop.',
            ),
          ];
    case 'forced_close':
      return [
        t(
          'A forced close happens if losses eat the money held for a trade; your stop always sits closer, so it comes first.',
        ),
      ];
    case 'margin_mode':
      return has(margin)
        ? [
            t('Isolated means only the '),
            { paise: margin },
            t(
              ' held for this trade can be lost to a forced close; cross lets your free balance back it too, so a forced close sits farther away but can take more.',
            ),
          ]
        : [
            t(
              'Isolated means only the money held for this trade can be lost to a forced close; cross lets your free balance back it too, so a forced close sits farther away but can take more.',
            ),
          ];
  }
}

/** The sentence as plain text, for labels and tests. */
export function explainerPlainText(parts: readonly ExplainerPart[]): string {
  return parts
    .map((p) =>
      'paise' in p ? formatRupees(p.paise, { whole: true, round: p.round ?? 'nearest' }) : p.text,
    )
    .join('');
}

// ---------------------------------------------------------------------------
// Which words he has seen. Storage can be blocked or hold junk: both read as
// "seen nothing", and a failed write simply means the underline stays.
// ---------------------------------------------------------------------------

export const EXPLAINERS_STORAGE_KEY = 'kisa-trade-terms';

interface Store {
  getItem: (key: string) => string | null;
  setItem: (key: string, value: string) => void;
}

const isTerm = (value: unknown): value is ExplainerTerm =>
  typeof value === 'string' && (EXPLAINER_TERMS as readonly string[]).includes(value);

export function readSeenExplainers(storage: Store): Set<ExplainerTerm> {
  try {
    const raw = storage.getItem(EXPLAINERS_STORAGE_KEY);
    if (raw === null) return new Set();
    const parsed: unknown = JSON.parse(raw);
    return new Set(Array.isArray(parsed) ? parsed.filter(isTerm) : []);
  } catch {
    return new Set();
  }
}

export function markExplainerSeen(term: ExplainerTerm, storage: Store): void {
  const seen = readSeenExplainers(storage);
  seen.add(term);
  try {
    storage.setItem(EXPLAINERS_STORAGE_KEY, JSON.stringify([...seen]));
  } catch {
    // Not stored; the underline stays until it can be.
  }
}
