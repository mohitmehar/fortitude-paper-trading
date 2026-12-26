'use client';

import Link from 'next/link';
import { useId, useRef, useState } from 'react';

import { askKisa, BrowserApiError } from '@/lib/api/browser';
import type { KisaAnswer } from '@/lib/wire/kisa';

/**
 * Ask Kisa, live. Drop it into any signed-in screen: `<KisaChat />`.
 *
 * Each question goes up on its own and the answer comes back assembled by the
 * api: every figure in a sentence is a code-computed fact, listed under "Where
 * these figures come from". Kisa reads only - she has no order tool, and a
 * request to place, change or close anything is declined with the place he can
 * do it himself (CLAUDE.md rule 3). Nothing secure happens in chat.
 *
 * Earlier answers are kept on this screen only; none is ever sent back up.
 */

export interface KisaChatProps {
  /** Starter questions shown before the first one. */
  suggestions?: readonly string[];
  /** Placeholder for the input. */
  placeholder?: string;
  /** Extra classes for the outer element. */
  className?: string;
}

type Turn =
  | { id: number; question: string; state: 'asking' }
  | { id: number; question: string; state: 'answered'; answer: KisaAnswer }
  | { id: number; question: string; state: 'failed'; message: string };

const DEFAULT_SUGGESTIONS = [
  'What is my stop on gold?',
  'How much margin is locked?',
  'What does leverage mean here?',
] as const;

const FAILED = 'Kisa could not answer just now. Try again in a moment.';

function failureMessage(error: unknown): string {
  if (error instanceof BrowserApiError && error.detail) return error.detail;
  return FAILED;
}

export function KisaAnswerView({ answer }: { answer: KisaAnswer }) {
  return (
    <div className="flex flex-col gap-2">
      {answer.sentences.map((s, i) => (
        <p key={i} className="whitespace-pre-line text-sm leading-relaxed">
          {s.text}
        </p>
      ))}
      {answer.facts.length > 0 ? (
        <details className="group">
          <summary className="text-link hover:text-link-hover flex min-h-11 cursor-pointer list-none items-center gap-1 text-[13px] [&::-webkit-details-marker]:hidden">
            Where these figures come from
            <span aria-hidden="true" className="transition-transform group-open:rotate-90">
              ›
            </span>
          </summary>
          <ul className="bg-high rounded-section divide-line divide-y px-3 py-1 text-[13px]">
            {answer.facts.map((f) => (
              <li key={f.id} className="py-1.5">
                <span className="text-fg-3">{f.label}: </span>
                {f.href ? (
                  <Link href={f.href} className="text-link hover:text-link-hover">
                    {f.value}
                  </Link>
                ) : (
                  <span>{f.value}</span>
                )}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {answer.links.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {answer.links.map((l) => (
            <Link
              key={l.href}
              href={l.href}
              className="rounded-control border-line-faint text-link hover:text-link-hover hover:bg-hover inline-flex min-h-11 items-center border px-3.5 text-sm font-medium"
            >
              {l.label}
            </Link>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function KisaChat({
  suggestions = DEFAULT_SUGGESTIONS,
  placeholder = 'Ask Kisa',
  className = '',
}: KisaChatProps) {
  const inputId = useId();
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const next = useRef(1);
  const busy = turns.some((t) => t.state === 'asking');

  async function ask(question: string) {
    const words = question.trim();
    if (!words || busy) return;
    const id = next.current++;
    // His own last question, so a follow-up ("and silver?") can be read. Only
    // his words go back up, never Kisa's answer (rule 3).
    const previous = turns.length > 0 ? turns[turns.length - 1].question : undefined;
    setDraft('');
    setTurns((all) => [...all, { id, question: words, state: 'asking' }]);
    try {
      const answer = await askKisa(words, previous);
      setTurns((all) =>
        all.map((t) => (t.id === id ? { id, question: words, state: 'answered', answer } : t)),
      );
    } catch (error) {
      const message = failureMessage(error);
      setTurns((all) =>
        all.map((t) => (t.id === id ? { id, question: words, state: 'failed', message } : t)),
      );
    }
  }

  return (
    <div className={`flex min-h-0 flex-col ${className}`}>
      <div
        className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4"
        aria-live="polite"
        aria-busy={busy}
      >
        {turns.length === 0 ? (
          <div className="flex flex-col gap-2">
            <p className="text-fg-2 text-sm">
              Ask about your positions, orders, limits, an instrument or a term. I read your
              numbers; I don&rsquo;t give tips and I can&rsquo;t place trades.
            </p>
            <div className="flex flex-wrap gap-2">
              {suggestions.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => void ask(s)}
                  className="rounded-control border-line-faint text-fg hover:bg-hover inline-flex min-h-11 items-center border px-3 text-left text-[13px]"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {turns.map((t) => (
          <div key={t.id} className="flex flex-col gap-2">
            <p className="bg-hover self-end rounded-xl rounded-br-sm px-3.5 py-2 text-sm">
              {t.question}
            </p>
            {t.state === 'asking' ? (
              <p role="status" className="text-fg-3 text-sm">
                Kisa is looking at your numbers&hellip;
              </p>
            ) : t.state === 'failed' ? (
              <p role="alert" className="text-fg-2 text-sm">
                {t.message}
              </p>
            ) : (
              <KisaAnswerView answer={t.answer} />
            )}
          </div>
        ))}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void ask(draft);
        }}
        className="border-line-strong border-t p-3"
      >
        <div className="flex items-center gap-2">
          <label htmlFor={inputId} className="sr-only">
            Ask Kisa
          </label>
          <input
            id={inputId}
            type="text"
            autoComplete="off"
            maxLength={500}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={placeholder}
            className="rounded-control border-line-strong bg-high text-fg placeholder:text-fg-3 focus-visible:border-link min-h-11 min-w-0 flex-1 border px-3.5 text-sm"
          />
          <button
            type="submit"
            disabled={busy || draft.trim() === ''}
            aria-label="Send question"
            className="rounded-control bg-accent inline-flex min-h-11 min-w-11 items-center justify-center font-bold text-white disabled:opacity-60"
          >
            <span aria-hidden="true">↑</span>
          </button>
        </div>
        <p className="text-fg-3 mt-1 text-xs">
          Kisa reads only. She can&rsquo;t place, change or close a trade.
        </p>
      </form>
    </div>
  );
}
