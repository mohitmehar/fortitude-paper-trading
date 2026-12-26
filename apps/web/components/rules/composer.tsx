'use client';

import Link from 'next/link';
import { useEffect, useState, type ReactNode } from 'react';

import { Callout, KisaFace } from '@fortitude/ui';

import {
  amberChoice,
  BrowserApiError,
  fetchReadback,
  saveRule,
  saveRuleVersion,
} from '../../lib/api/browser';
import type { ReadbackResponse, SavedRule } from '../../lib/wire/rules';
import { ReadbackCard } from './readback-card';
import { UnsupportedCard } from './unsupported-card';

/**
 * S20, the composer (P1, P2), drawn as a conversation with Kisa.
 *
 * He types a rule in English. The screen shows **his own words** back as his
 * side of the conversation, and Kisa's reply holds a read-back card built by
 * code. Kisa's lines here are **fixed copy written by this file** - an opening,
 * and a one-line summary built from the read-back's own counts. The model's
 * prose is never on screen: a case's one-line label is the only string it
 * writes, and it arrives inside the validated read-back.
 *
 * The rules this component exists to keep:
 *
 * 1. **A rule without a stop can never be made runnable.** The backend refuses
 *    it, and so does this screen: when the read-back comes back with
 *    `NO_STOP_POSSIBLE` there is no confirm control at all, not a disabled one,
 *    because a greyed-out button implies a way through.
 * 2. **Amber before confirm.** Confirm is disabled while any AI-filled value is
 *    unconfirmed, and the count is on the card.
 * 3. **Nothing the model wrote is sent back up.** Each turn posts only the text
 *    he typed.
 * 4. **A refusal is shown as a refusal.** `POST /v1/rules/readback` answers 503
 *    while the api holds no model key: `rules_port.UnavailableRules` refuses
 *    with `copy.RULES_UNAVAILABLE`. A stand-in read-back here would be the
 *    worst failure on the screen - he would confirm a rule nothing had parsed -
 *    so the server's own sentence is what Kisa says, and there is no confirm
 *    control to reach.
 *
 * Q25: what the vocabulary cannot express comes back as "I can't do that yet"
 * with the nearest rule. The examples include one, so he meets that honestly
 * rather than by accident.
 */

const MAX_CHARS = 600;
const MAX_TURNS = 20;

const EXAMPLES = [
  'Buy gold when it falls 2% in a day. Sell at 3% up or after a week. Risk ₹500.',
  'Buy silver when RSI is below 30 and it is above the 200-day average.',
  'Buy gold when it falls 2% in a day, but only on Mondays.',
] as const;

/** Any letter that is not Latin: Hindi, Tamil, Arabic and the like. Digits, ₹ and punctuation pass. */
export function isNotEnglishScript(text: string): boolean {
  return /\p{L}/u.test(text.replace(/\p{Script=Latin}/gu, ''));
}

/** "+ New rule" fires this; an open composer starts again from a clean box. */
export const NEW_RULE_EVENT = 'fortitude:new-rule';

interface Turn {
  id: number;
  words: string;
}

/**
 * `ruleId` turns the composer into an edit of that rule: the save goes to
 * `POST /v1/rules/{id}/versions` and makes the next version, or answers that
 * nothing changed. The running version is untouched either way.
 */
export function Composer({ ruleId }: { ruleId?: string } = {}) {
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [answer, setAnswer] = useState<ReadbackResponse | null>(null);
  const [confirmed, setConfirmed] = useState<ReadonlySet<string>>(new Set());
  const [state, setState] = useState<'idle' | 'reading' | 'error'>('idle');
  const [refused, setRefused] = useState<string | null>(null);
  const [saved, setSaved] = useState<SavedRule | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [language, setLanguage] = useState(false);

  useEffect(() => {
    if (ruleId !== undefined) return;
    const fresh = () => {
      setDraft('');
      setTurns([]);
      setAnswer(null);
      setConfirmed(new Set());
      setState('idle');
      setRefused(null);
      setSaved(null);
      setSaveError(null);
      setLanguage(false);
    };
    window.addEventListener(NEW_RULE_EVENT, fresh);
    return () => window.removeEventListener(NEW_RULE_EVENT, fresh);
  }, [ruleId]);

  const noStop =
    answer?.refusal?.reason === 'NO_STOP_POSSIBLE' ||
    (answer?.unsupported.some((p) => p.reason === 'NO_STOP_POSSIBLE') ?? false);
  const amberLines = answer?.cases.flatMap((c) => c.lines).filter((line) => line.amber) ?? [];
  const amberLeft = amberLines.filter((line) => !confirmed.has(line.valueRef)).length;
  const caseCount = answer?.cases.length ?? 0;
  const hasRule = caseCount > 0;
  const canConfirm = hasRule && !noStop && amberLeft === 0;
  const outOfTurns = turns.length >= MAX_TURNS;
  const unavailable = refused !== null;

  /**
   * The words the server re-reads when he saves.
   *
   * His last message, not the conversation: the save is "confirm what is on the
   * card", and the card was read back from that message.
   */
  const lastWords = turns.length === 0 ? '' : turns[turns.length - 1]!.words;

  async function confirm() {
    if (!canConfirm || saving || lastWords.length === 0) return;
    setSaving(true);
    setSaveError(null);
    try {
      // Only what he settled travels back up, as the two halves of each line's
      // `valueRef`. Nothing the model wrote is sent (rule 3).
      const choices = [...confirmed].map(amberChoice);
      const options = { acknowledged: answer?.unsupported.some((p) => p.needsAck) ?? false };
      setSaved(
        ruleId === undefined
          ? await saveRule(lastWords, choices, options)
          : await saveRuleVersion(ruleId, lastWords, choices, options),
      );
    } catch (error) {
      setSaveError(
        error instanceof BrowserApiError && error.detail !== undefined
          ? error.detail
          : 'That could not be saved. Try again.',
      );
    } finally {
      setSaving(false);
    }
  }

  async function send(words: string, again = false) {
    const text = words.trim();
    if (text.length === 0 || (outOfTurns && !again) || state === 'reading') return;
    // Said kindly, before anything is sent, and his words stay where they are.
    if (isNotEnglishScript(text)) {
      setLanguage(true);
      return;
    }
    setLanguage(false);
    // A retry is the same message again, not a new turn.
    if (!again) setTurns((previous) => [...previous, { id: previous.length, words: text }]);
    setDraft('');
    setState('reading');
    setSaved(null);
    setSaveError(null);
    setRefused(null);
    try {
      const next = await fetchReadback(text);
      setAnswer(next);
      setConfirmed(new Set());
      setState('idle');
    } catch (error) {
      // His words go back in the box so he can edit them or send them again.
      setDraft((current) => (current.trim() === '' ? text : current));
      // 503 is the server saying rule writing is not wired, and retrying will
      // not help. Its own sentence is better than ours, so it is shown as sent.
      if (error instanceof BrowserApiError && error.unavailable) {
        setAnswer(null);
        setRefused(error.detail ?? 'Rule writing is not available right now.');
      }
      setState('error');
    }
  }

  return (
    <section
      aria-label={ruleId === undefined ? 'Write a rule with Kisa' : 'Change this rule with Kisa'}
      className="panel flex min-h-[420px] min-w-0 flex-col p-4 sm:p-5"
    >
      <ol aria-label="Your conversation with Kisa" className="flex flex-1 flex-col gap-3">
        {ruleId === undefined ? null : (
          <KisaSays>
            Tell me the whole rule again, with your change in it. Saving makes the next version; the
            version that is running carries on until you switch it on.
          </KisaSays>
        )}
        <KisaSays>
          Tell me a rule the way you would say it: when something happens, buy or sell, and how much
          you will risk. I read it back one line at a time, and anything you did not say I fill in{' '}
          <span className="text-amber font-semibold">in amber</span> for you to confirm.
        </KisaSays>

        {turns.map((turn) => (
          <li key={turn.id} className="flex justify-end">
            <p className="bg-fg max-w-[85%] rounded-[18px] rounded-br-md px-4 py-2.5 text-sm text-white">
              {turn.words}
            </p>
          </li>
        ))}

        {turns.length === 0 ? null : state === 'reading' ? (
          <KisaSays>Reading it…</KisaSays>
        ) : unavailable ? (
          <KisaSays mood="oh">
            <section aria-label="Rule writing unavailable">
              <p className="font-medium">{refused}</p>
              <p className="text-fg-2 mt-1.5 text-[13px]">
                Your words are kept above and in the box below. Nothing was read back, so there is
                nothing to confirm - a rule you confirmed here would not be the rule you typed.
              </p>
              <p className="text-fg-2 mt-1.5 text-[13px]">
                When it works, I will read your rule back one line at a time. You confirm each amber
                value, and only then is it saved. Nothing runs until you switch it on.
              </p>
              <TryAgain onClick={() => void send(lastWords, true)} />
            </section>
          </KisaSays>
        ) : state === 'error' ? (
          <KisaSays mood="oh">
            <p>Couldn&apos;t read that. Try again, or say it a different way.</p>
            <TryAgain onClick={() => void send(lastWords, true)} />
          </KisaSays>
        ) : answer === null ? null : (
          <KisaSays wide>
            {hasRule ? (
              <p>
                I read that as <span className="num">{caseCount}</span>{' '}
                {caseCount === 1 ? 'case' : 'cases'}
                {answer.instrument === null ? '' : ` on ${answer.instrument}`}.{' '}
                {amberLines.length === 0
                  ? 'You said everything I need.'
                  : 'What you did not say is in amber. Tap each one to make it yours.'}
              </p>
            ) : null}
            <div className={`flex flex-col gap-3 ${hasRule ? 'mt-3' : ''}`}>
              {answer.question === null ? null : <Callout tone="info">{answer.question}</Callout>}

              {answer.cases.map((readbackCase) => (
                <ReadbackCard
                  key={readbackCase.caseId}
                  readbackCase={readbackCase}
                  confirmed={confirmed}
                  onConfirm={(valueRef) =>
                    setConfirmed((previous) => new Set(previous).add(valueRef))
                  }
                  footer={answer.footer}
                  notes={answer.notes}
                />
              ))}

              {answer.unsupported.map((part) => (
                <UnsupportedCard
                  key={`${part.reason}-${part.quote}`}
                  part={part}
                  supportedSummary={answer.supportedSummary}
                  onUseNearest={
                    part.nearest === null
                      ? undefined
                      : (chosen) => {
                          if (chosen.nearest === null) return;
                          setAnswer({
                            ...answer,
                            cases: [chosen.nearest],
                            unsupported: answer.unsupported.filter((p) => p !== chosen),
                            amberCount: chosen.nearest.lines.filter((l) => l.amber).length,
                          });
                          setConfirmed(new Set());
                        }
                  }
                />
              ))}

              {noStop ? (
                <Callout tone="warning">
                  {answer.refusal?.message ??
                    'Every rule needs a stop, so this one cannot be made runnable.'}{' '}
                  Tell me how far below your entry the stop should sit.
                </Callout>
              ) : hasRule ? (
                saved === null ? (
                  <div>
                    <button
                      type="button"
                      disabled={!canConfirm || saving}
                      onClick={() => void confirm()}
                      aria-describedby={canConfirm ? undefined : 'confirm-note'}
                      className="rounded-control bg-accent min-h-11 w-full px-5 text-sm font-medium text-white disabled:opacity-50"
                    >
                      {saving ? 'Saving…' : 'Confirm this rule'}
                    </button>
                    {canConfirm ? null : (
                      <p id="confirm-note" className="text-amber mt-2 text-center text-xs">
                        Confirm the <span className="num">{amberLeft}</span> amber value
                        {amberLeft === 1 ? '' : 's'} first.
                      </p>
                    )}
                    <p className="text-fg-3 mt-2 text-center text-xs">
                      Saving makes a version. Nothing runs until it is tested and you switch it on.
                    </p>
                    {saveError === null ? null : (
                      <Callout tone="warning" className="mt-3">
                        {saveError}
                      </Callout>
                    )}
                  </div>
                ) : (
                  <div className="rounded-kisa border-protected-line bg-protected-bg border p-4">
                    <p role="status" className="text-sm">
                      {saved.noChange ? (
                        saved.message
                      ) : (
                        <>
                          Saved as version <span className="num">{saved.version}</span>.{' '}
                          {saved.message}
                        </>
                      )}
                    </p>
                    <Link
                      href={`/rules/${saved.ruleId}`}
                      className="text-link hover:text-link-hover mt-2 inline-flex min-h-11 items-center text-sm font-semibold"
                    >
                      {ruleId === undefined ? 'Test it on past prices →' : 'See its versions →'}
                    </Link>
                  </div>
                )
              ) : null}
            </div>
          </KisaSays>
        )}
      </ol>

      <p className="text-fg-3 mt-4 flex items-center gap-1.5 text-xs">
        <span aria-hidden="true" className="bg-kisa size-1.5 rounded-full" />
        Kisa writes it down. Code checks and tests it. Only your slide runs it.
      </p>

      <form
        onSubmit={(event) => {
          event.preventDefault();
          void send(draft);
        }}
        className="mt-3"
      >
        <label htmlFor="rule-words" className="sr-only">
          Your rule, in your own words
        </label>
        <div className="border-line-strong bg-raised focus-within:border-kisa focus-within:ring-kisa-soft flex items-end gap-2 rounded-[28px] border p-1.5 pl-3 shadow-sm focus-within:ring-4">
          <textarea
            id="rule-words"
            name="rule-words"
            rows={2}
            maxLength={MAX_CHARS}
            value={draft}
            disabled={outOfTurns}
            placeholder="Describe how you trade, case by case"
            onChange={(event) => {
              setDraft(event.target.value);
              if (language) setLanguage(false);
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                void send(draft);
              }
            }}
            aria-describedby="rule-words-note"
            className="text-fg placeholder:text-fg-3 min-h-11 w-full flex-1 resize-none bg-transparent px-2 py-2 text-sm outline-none"
          />
          <button
            type="submit"
            disabled={draft.trim().length === 0 || state === 'reading' || outOfTurns}
            aria-label={state === 'reading' ? 'Reading…' : 'Read it back'}
            title="Read it back"
            className="bg-fg grid size-11 shrink-0 place-items-center rounded-full text-lg text-white disabled:opacity-40"
          >
            <span aria-hidden="true">{state === 'reading' ? '…' : '↑'}</span>
          </button>
        </div>
        {language ? (
          <p role="status" className="text-amber mt-1.5 text-[13px]">
            I can only read rules written in English for now. Your words are still in the box -
            could you write the rule in English? Numbers and ₹ are fine.
          </p>
        ) : null}
        <p id="rule-words-note" className="text-fg-3 mt-1.5 text-right text-xs">
          {outOfTurns ? (
            'That is 20 turns. Start a new rule.'
          ) : (
            <>
              <span className="num">{draft.length}</span> / <span className="num">{MAX_CHARS}</span>{' '}
              · English only for now
            </>
          )}
        </p>
      </form>

      {turns.length === 0 ? (
        <div className="mt-2">
          <p className="text-fg-2 text-[13px]">Try one of these:</p>
          <ul className="mt-2 flex flex-wrap gap-2">
            {EXAMPLES.map((example) => (
              <li key={example}>
                <button
                  type="button"
                  onClick={() => setDraft(example)}
                  className="border-line-strong bg-raised text-fg-2 hover:text-fg hover:bg-hover min-h-11 rounded-full border px-4 py-2 text-left text-[13px]"
                >
                  {example}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

function TryAgain({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="border-line-strong bg-raised hover:bg-hover mt-2 inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold"
    >
      Try again
    </button>
  );
}

/** One of Kisa's lines: her face, then a bubble. Every word is passed in by code. */
function KisaSays({
  children,
  mood = 'smile',
  wide = false,
}: {
  children: ReactNode;
  mood?: 'smile' | 'oh';
  wide?: boolean;
}) {
  return (
    <li className="flex items-start gap-2.5">
      <KisaFace size={34} mood={mood} className="shrink-0" />
      <div
        className={`bg-kisa-soft text-fg rounded-[18px] rounded-tl-md px-4 py-3 text-sm ${
          wide ? 'min-w-0 flex-1' : 'max-w-[90%]'
        }`}
      >
        {children}
      </div>
    </li>
  );
}
