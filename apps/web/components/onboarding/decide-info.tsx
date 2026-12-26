import type { ReactNode } from 'react';

/**
 * What each answer to "How do you decide?" means here (S04, G5): the one line
 * under its card, Kisa's reply, and what home leads with for it - which is
 * what `components/home/lead.tsx` actually draws, so the promise and the
 * screen cannot drift apart without this file changing too.
 *
 * The api holds the answer codes and the reassurance; these are fixed UI lines.
 */
export interface DecideInfo {
  line: string;
  reply: string;
  home: string;
  tone: 'go' | 'kisa' | 'amber' | 'plain';
  soon?: boolean;
}

export const DECIDE_INFO: Readonly<Record<string, DecideInfo>> = {
  news: {
    line: 'I follow what’s happening in the world.',
    reply: 'Good. I’ll keep the headlines close.',
    home: 'Your home will open with headlines first.',
    tone: 'go',
  },
  research: {
    line: 'I read what analysts write.',
    reply: 'Good. I’ll put the research up front, and keep my own view out of it.',
    home: 'Your home will open with the research views first.',
    tone: 'go',
  },
  charts: {
    line: 'I read the price lines.',
    reply: 'Nice. I’ll show you the chart first.',
    home: 'Your home will open with the gold chart one tap away.',
    tone: 'plain',
  },
  link: {
    line: 'Someone shares an idea and I check it.',
    reply: 'Got it. Links and screenshots are coming later, so we’ll start on the chart.',
    home: 'For now your home opens with the gold chart. Trading from a link is coming later.',
    tone: 'amber',
    soon: true,
  },
  strategy: {
    line: 'Pick a tested plan and watch it on paper.',
    reply: 'Great. I’ll show you plans with their track record, losses included.',
    home: 'Your home will open with strategies first.',
    tone: 'kisa',
  },
};

function svg(children: ReactNode) {
  return (
    <svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export function decideIcon(answer: string): ReactNode {
  switch (answer) {
    case 'news':
      return svg(
        <>
          <rect x="3" y="4" width="18" height="16" rx="3" />
          <path d="M7 9h10M7 13h10M7 17h6" />
        </>,
      );
    case 'research':
      return svg(
        <>
          <path d="M5 4h10l4 4v12H5z" />
          <path d="M15 4v4h4M8 12h8M8 16h5" />
        </>,
      );
    case 'link':
      return svg(
        <>
          <path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1" />
          <path d="M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1" />
        </>,
      );
    case 'strategy':
      return svg(
        <>
          <path d="M12 3l1.8 4.6L18.5 9l-4.7 1.4L12 15l-1.8-4.6L5.5 9l4.7-1.4z" />
          <path d="M18 15l.9 2.1L21 18l-2.1.9L18 21l-.9-2.1L15 18l2.1-.9z" />
        </>,
      );
    default:
      return svg(
        <>
          <path d="M3 3v18h18" />
          <path d="M7 15l4-4 3 3 5-6" />
        </>,
      );
  }
}
