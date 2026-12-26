'use client';

import { useRef, useSyncExternalStore, type ReactNode } from 'react';

import { MoneyText } from '@fortitude/ui';

import { useKisa } from './kisa';
import {
  explain,
  markExplainerSeen,
  readSeenExplainers,
  type ExplainerFigures,
  type ExplainerTerm,
} from '../lib/explainers';

const SEEN_EVENT = 'kisa-terms-seen';

function subscribeSeen(onChange: () => void): () => void {
  window.addEventListener(SEEN_EVENT, onChange);
  window.addEventListener('storage', onChange);
  return () => {
    window.removeEventListener(SEEN_EVENT, onChange);
    window.removeEventListener('storage', onChange);
  };
}

function seenSnapshot(): readonly ExplainerTerm[] {
  try {
    return [...readSeenExplainers(window.localStorage)];
  } catch {
    return [];
  }
}
/** The phrases that mark a term in words the server wrote, longest first. */
const PHRASES: readonly [RegExp, ExplainerTerm][] = [
  [/forced close/i, 'forced_close'],
  [/margin mode/i, 'margin_mode'],
  [/mark price/i, 'mark_price'],
  [/leverage/i, 'leverage'],
  [/funding/i, 'funding'],
];

/**
 * Words with the first mention of each term made tappable. The words are the
 * server's or the card's own and are never changed, only wrapped.
 */
export function withExplainers(text: string, figures?: ExplainerFigures): ReactNode {
  const hits: { start: number; end: number; term: ExplainerTerm }[] = [];
  for (const [pattern, term] of PHRASES) {
    const match = pattern.exec(text);
    if (match === null) continue;
    const start = match.index;
    const end = start + match[0].length;
    if (hits.some((h) => start < h.end && end > h.start)) continue;
    hits.push({ start, end, term });
  }
  if (hits.length === 0) return text;
  hits.sort((a, b) => a.start - b.start);
  const out: ReactNode[] = [];
  let at = 0;
  for (const hit of hits) {
    if (hit.start > at) out.push(text.slice(at, hit.start));
    out.push(
      <ExplainTerm key={hit.start} term={hit.term} figures={figures}>
        {text.slice(hit.start, hit.end)}
      </ExplainTerm>,
    );
    at = hit.end;
  }
  if (at < text.length) out.push(text.slice(at));
  return <>{out}</>;
}

/**
 * A word on a trade that Kisa explains on tap (T7). Dotted underline until he
 * has seen it once on this browser; after that it reads as plain text but can
 * still be tapped. The sentence is fixed copy from `lib/explainers.ts`, with
 * the card's own figures rendered by `<MoneyText/>`.
 */
export function ExplainTerm({
  term,
  figures,
  children,
}: {
  term: ExplainerTerm;
  figures?: ExplainerFigures;
  children: ReactNode;
}) {
  const kisa = useKisa();
  const ref = useRef<HTMLButtonElement>(null);
  // Every copy of a word on the screen loses its underline together, so the
  // seen set is an external store: storage, plus an event when it changes.
  // The server render counts everything as seen, so the first paint never
  // flashes an underline that storage would then take away.
  const seen = useSyncExternalStore(
    subscribeSeen,
    () => seenSnapshot().includes(term),
    () => true,
  );

  const sentence = (
    <span>
      {explain(term, figures).map((part, i) =>
        'paise' in part ? (
          <b key={i}>
            <MoneyText paise={part.paise} whole round={part.round} />
          </b>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </span>
  );

  return (
    <button
      ref={ref}
      type="button"
      data-term={term}
      data-seen={seen ? 'true' : 'false'}
      title="Tap and Kisa explains"
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        kisa.point(ref.current, sentence, { yes: 'Got it', noSpot: true });
        try {
          markExplainerSeen(term, window.localStorage);
        } catch {
          // Storage blocked: the underline stays.
        }
        window.dispatchEvent(new Event(SEEN_EVENT));
      }}
      className={`inline cursor-help border-b-[1.5px] border-dotted p-0 text-inherit [font:inherit] ${
        seen ? 'border-transparent' : 'border-kisa-deep'
      }`}
    >
      {children}
    </button>
  );
}
