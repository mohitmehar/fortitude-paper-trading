/**
 * Kisa's fixed explanations: the plain words every first trade runs into, said
 * the same way every time, with no model and no network.
 *
 * Why it exists. The answers to "What is a stop?" and "What does leverage mean
 * here?" are the first things a beginner asks, and they are the app's own
 * suggestion chips. When the model is unreachable Kisa used to answer them with
 * "can't answer right now", which leaves a beginner with nothing. These are
 * definitions, not the trader's numbers, so code can answer them.
 *
 * What this is not. It is never advice and never about his own figures: a
 * question that names his own stop, trade or balance ("what is my stop on
 * gold?") is not a definition and goes to Kisa as before. Every answer says it
 * is a fixed explanation. The model has no part in it (CLAUDE.md rule 3), and
 * nothing here is stored or fed back into a prompt.
 *
 * One source for the words. The five terms the trade screens already explain
 * on tap (`lib/explainers.ts`) are read from there, not copied.
 */

import { explain, explainerPlainText, type ExplainerTerm } from './explainers';
import { MAX_LEVERAGE } from './instruments';
import type { KisaAnswer } from './wire/kisa';

interface Entry {
  id: string;
  /** What he might call it, matched against the lower-cased, plain question. */
  names: readonly RegExp[];
  sentences: readonly string[];
}

const fromExplainer = (term: ExplainerTerm): string => explainerPlainText(explain(term));

const ENTRIES: readonly Entry[] = [
  {
    id: 'gap',
    names: [/\bgaps?\b/, /\bjumps? (past|through)\b/],
    sentences: [
      'If the price jumps past your stop, the close fills at the next price actually on offer, which can be a little worse than the stop price.',
      'The stop still closes the trade; it just cannot promise the exact price in a fast market.',
    ],
  },
  {
    id: 'stop',
    names: [/\bstop(s|[- ]?loss)?\b/],
    sentences: [
      'A stop is the price at which Fortitude closes your trade to keep a loss small.',
      'Every trade has one, set before you start. It is sized so that the most you can lose at the stop is the rupee figure on your card.',
      'It triggers on the mark price. In a fast market the close can fill a little past the stop price.',
    ],
  },
  {
    id: 'leverage',
    names: [/\bleverage\b/, /\bleveraged\b/],
    sentences: [fromExplainer('leverage'), `Fortitude never goes above ${MAX_LEVERAGE}x.`],
  },
  {
    id: 'mark_price',
    names: [/\bmark[- ]?price\b/, /\bmark\b/],
    sentences: [fromExplainer('mark_price')],
  },
  {
    id: 'forced_close',
    names: [/\bforced[- ]?close\b/, /\bliquidat/, /\bforce[- ]?closed\b/],
    sentences: [fromExplainer('forced_close')],
  },
  {
    id: 'funding',
    names: [/\bfunding\b/],
    sentences: [fromExplainer('funding')],
  },
  {
    id: 'margin_mode',
    names: [/\b(isolated|cross)\b/, /\bmargin mode\b/],
    sentences: [fromExplainer('margin_mode')],
  },
  {
    id: 'margin',
    names: [/\bmargin\b/],
    sentences: [
      'Margin is the part of your paper money held back while a trade is open. It comes back when the trade closes.',
      'Free money is what is not held back. Your header shows how much of your paper money is free.',
    ],
  },
  {
    id: 'paper_money',
    names: [
      /\bpaper (money|trading|trade|rupees)\b/,
      /\bpractice money\b/,
      /\bvirtual (money|rupees)\b/,
    ],
    sentences: [
      'Paper money is practice money. Every trade here uses virtual rupees at live prices, so you can learn how a trade behaves without risking real money.',
      'Nothing here is real money, and nothing here is a broker account.',
    ],
  },
  {
    id: 'rupees_at_risk',
    names: [
      /\bmost (you|i) can lose\b/,
      /\brupees? at risk\b/,
      /\bat risk\b/,
      /\bmax(imum)? loss\b/,
    ],
    sentences: [
      'The most you can lose is what you lose in rupees if your stop is hit, fees included.',
      'You choose it first, and the size of the trade is worked out from it, so the figure is set before you place anything.',
    ],
  },
  {
    id: 'markets',
    names: [
      /\bwhat (is|are) (gold|silver|oil|crude)( here)?\b/,
      /\b(gold|silver|oil|crude) here\b/,
      /\bwhat (do|does) (gold|silver|oil|crude) (mean|track)\b/,
    ],
    sentences: [
      'Gold, silver and oil here are paper trades that follow their live prices. You pick up or down and a stop; you never own any gold, silver or oil.',
      'Each trade shows its result in rupees. The market list shows which of them are open right now.',
    ],
  },
  {
    id: 'lose_more',
    names: [
      /\b(lose|loss) more than (i|you) (put|invest|have)\b/,
      /\bmore than (i|you) (put|invested|have)\b/,
      /\bmore than my (paper )?(money|balance)\b/,
    ],
    sentences: [
      'Not in a way that matters here: this is paper money, so nothing real is ever at stake.',
      'Each trade is sized so that its stop costs no more than the rupee figure on its card. A forced close sits further out to keep one trade’s loss within the money held for it.',
    ],
  },
  {
    id: 'limit_market',
    names: [
      /\blimit (order|price)?\b.*\bmarket\b/,
      /\bmarket (order)?\b.*\blimit\b/,
      /\bmarket order\b/,
      /\blimit order\b/,
      /\blimit vs\b/,
    ],
    sentences: [
      'A market order trades right now, at the best price on offer.',
      'A limit order waits until the price reaches the number you set, and may never fill. Either way, the stop goes in with the trade.',
    ],
  },
];

/** Marks the answer as fixed text, in every answer. Never advice. */
const FIXED = 'That is a fixed explanation of the word, not advice and not about your own trades.';

const INTRO =
  /^(can i|could i|will i|what|whats|what s|explain|define|describe|tell me|how does|how do|how is|how are|meaning of|why do i need|why is there|what happens)\b/;
/** "what is my stop on gold": his own figures, which only live answers can give. */
const PERSONAL =
  /\bmy\b\s+\w+(\s+\w+)?\s+(on|for|in|at)\b|\bmy (open|positions?|balance|trades?|limits?)\b/;

function normalise(question: string): string {
  return question
    .toLowerCase()
    .replace(/[’']/g, ' ')
    .replace(/[^a-z0-9&% ]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * A fixed explanation for a definition question, or `null` when the question
 * is about something else (his own numbers, a market, a tip) and Kisa should
 * answer it as she does today.
 */
export function glossaryAnswer(question: string): KisaAnswer | null {
  const q = normalise(question);
  if (q === '' || q.length > 90 || PERSONAL.test(q)) return null;
  const bare = q.split(' ').length <= 4;
  if (!INTRO.test(q) && !bare) return null;
  const hit = ENTRIES.find((e) => e.names.some((n) => n.test(q)));
  if (hit === undefined) return null;
  return {
    status: 'answered',
    reason: '',
    sentences: [...hit.sentences, FIXED].map((text) => ({ text, facts: [] })),
    facts: [],
    links: [],
    toolsUsed: [],
    note: 'Fixed explanation',
    askedAt: new Date().toISOString(),
  };
}

/** The entries' ids, for tests. */
export const GLOSSARY_IDS: readonly string[] = ENTRIES.map((e) => e.id);
