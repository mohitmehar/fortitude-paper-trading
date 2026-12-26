'use client';

import Link from 'next/link';
import { useMemo, useRef, useState, useSyncExternalStore, type FormEvent } from 'react';

import {
  KisaAnswerView,
  KisaFace,
  ShowMeAround,
  useFirstVisitTour,
  type KisaTourStep,
} from '@/components/kisa';
import { CHIP, LABEL } from '@/components/onboarding/styles';
import { askKisa, BrowserApiError } from '@/lib/api/browser';
import { greetingFor, istHour } from '@/lib/greeting';
import type { KisaAnswer } from '@/lib/wire/kisa';

/**
 * The top of home: a greeting, "What do you want to try today?", the ask bar
 * and the suggestion chips, plus Kisa's first-visit tour of the screen.
 *
 * The ask bar is Ask Kisa, live (`POST /v1/kisa/ask`): each question goes up
 * on its own and the answer comes back assembled by the api, every figure a
 * code-computed fact. Kisa reads only. A typed "buy gold" is declined with the
 * place he can do it himself; nothing here places, changes or approves
 * anything (rule 3, and rule 15: home is reachable from a push).
 *
 * Earlier answers stay on this screen only; none is ever sent back up.
 */

/** The greeting does not need to tick over while he is on the page. */
const noChange = () => () => undefined;

const QUESTIONS = [
  'How much do I lose if every stop hits?',
  'Explain my open trades',
  'How does a stop protect me?',
] as const;

/** How many answers stay on screen; older ones scroll off. */
const KEPT = 3;

type Turn =
  | { id: number; question: string; state: 'asking' }
  | { id: number; question: string; state: 'answered'; answer: KisaAnswer }
  | { id: number; question: string; state: 'failed'; message: string };

const FAILED = 'Kisa could not answer just now. Try again in a moment.';

export function HomeHero({ name }: { name: string | null }) {
  const hello = useSyncExternalStore(
    noChange,
    () => greetingFor(istHour(new Date())),
    () => 'Hello',
  );
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const next = useRef(1);
  const busy = turns.some((t) => t.state === 'asking');

  const steps = useMemo<KisaTourStep[]>(
    () => [
      {
        el: '#ask',
        text: 'Ask me anything in plain words: your trades, a market, a word you don’t know. I read your numbers; I can’t place a trade. You do that, with your slide.',
      },
      {
        el: '#money',
        text: (
          <>
            Your practice money. <b>If every stop hit</b> is what you’d lose, which is the number to
            watch.
          </>
        ),
      },
      // Home leads with his "How do you decide?" answer when it has one; a
      // step whose element is not on the page is skipped, so only one shows.
      {
        el: '#lead',
        text: 'You told me how you decide, so this comes first. Change it in Settings whenever you like.',
      },
      {
        el: '#summary',
        text: 'Each day you trade, I sum it up in rupees at 8 pm: what closed and what’s still open. What happened, never a tip.',
      },
      {
        el: '#context',
        text: 'What’s coming up on the calendar, and whether New York is open. US markets stay greyed out while it’s shut.',
      },
    ],
    [],
  );
  useFirstVisitTour('home', steps);

  async function ask(question: string) {
    const words = question.trim();
    if (!words || busy) return;
    const id = next.current++;
    setDraft('');
    setTurns((all) => [...all, { id, question: words, state: 'asking' as const }].slice(-KEPT));
    try {
      const answer = await askKisa(words);
      setTurns((all) =>
        all.map((t) => (t.id === id ? { id, question: words, state: 'answered', answer } : t)),
      );
    } catch (error) {
      const message = error instanceof BrowserApiError && error.detail ? error.detail : FAILED;
      setTurns((all) =>
        all.map((t) => (t.id === id ? { id, question: words, state: 'failed', message } : t)),
      );
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void ask(draft);
  };

  return (
    <div className="min-w-0">
      <div className="animate-rise mb-[22px] flex items-center gap-4">
        <KisaFace size={64} className="shrink-0" />
        <div className="min-w-0">
          <div className={LABEL}>{name ? `${hello}, ${name}` : hello}</div>
          <h1 className="font-display mt-1 text-[clamp(28px,4.4vw,42px)] font-bold leading-[1.08] tracking-[-0.02em]">
            What do you want to try today?
          </h1>
        </div>
      </div>

      <form
        id="ask"
        role="search"
        aria-label="Ask Kisa"
        onSubmit={submit}
        className="bg-raised border-line-faint shadow-lift focus-within:border-go focus-within:ring-info-bg flex items-center gap-3 rounded-full border-[1.5px] py-2 pl-5 pr-2 focus-within:ring-4"
      >
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          maxLength={500}
          autoComplete="off"
          placeholder="Ask Kisa, e.g. “what is a stop?”"
          aria-label="Ask Kisa a question"
          aria-describedby="ask-note"
          className="text-fg placeholder:text-fg-3 focus-visible:outline-none! min-h-11 min-w-0 flex-1 truncate bg-transparent text-base outline-none"
        />
        <button
          type="submit"
          aria-label="Send question"
          disabled={busy || draft.trim() === ''}
          className="bg-fg grid size-11 shrink-0 place-items-center rounded-full text-lg text-white transition disabled:opacity-40"
        >
          <span aria-hidden="true">↑</span>
        </button>
      </form>
      <p id="ask-note" className="text-fg-3 mt-2 pl-5 text-xs">
        Kisa reads only. She can’t place, change or close a trade.
      </p>

      {/* One sideways row on a phone, so the questions take one line, not five. */}
      <div className="max-[56.24rem]:-mx-4 max-[56.24rem]:flex-nowrap max-[56.24rem]:overflow-x-auto max-[56.24rem]:px-4 max-[56.24rem]:[&>*]:shrink-0 max-[56.24rem]:[scrollbar-width:none] mt-3.5 flex flex-wrap gap-2">
        <Link href="/trade/chart/gold" className={CHIP}>
          Buy or sell gold
        </Link>
        {QUESTIONS.map((q) => (
          <button
            key={q}
            type="button"
            className={CHIP}
            disabled={busy}
            onClick={() => void ask(q)}
          >
            {q}
          </button>
        ))}
        <ShowMeAround />
      </div>

      {turns.length > 0 ? (
        <section
          aria-label="Kisa’s answers"
          aria-live="polite"
          aria-busy={busy}
          className="bg-raised border-line rounded-card shadow-card mt-5 flex flex-col gap-4 border p-5"
        >
          {turns.map((t) => (
            <div key={t.id} className="flex flex-col gap-2">
              <p className="bg-paper-2 self-end rounded-[18px] rounded-br-md px-3.5 py-2 text-sm">
                {t.question}
              </p>
              <div className="flex gap-2.5">
                <KisaFace
                  size={28}
                  className="mt-0.5 shrink-0"
                  mood={t.state === 'failed' ? 'oh' : undefined}
                />
                <div className="min-w-0 flex-1">
                  {t.state === 'asking' ? (
                    <p role="status" className="text-fg-3 text-sm">
                      Looking at your numbers…
                    </p>
                  ) : t.state === 'failed' ? (
                    <p role="alert" className="text-fg-2 text-sm">
                      {t.message}
                    </p>
                  ) : (
                    <KisaAnswerView answer={t.answer} />
                  )}
                </div>
              </div>
            </div>
          ))}
        </section>
      ) : null}
    </div>
  );
}
