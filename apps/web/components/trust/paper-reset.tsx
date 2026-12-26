'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { MoneyText, SlideToConfirm, cn } from '@fortitude/ui';

import { confirmPaperReset, previewPaperReset } from '../../lib/api/actions';
import type { ResetDone, ResetPreview } from '../../lib/api/decode/actions';
import type { PaperAccountSettings } from '../../lib/wire/trust';

/**
 * "Start again": reset the paper account, in two steps, on the server's word
 * (`docs/design/kisa/settings.html`, the "Start again" block).
 *
 * He picks an amount: a preset or his own. Step one asks the server what a
 * reset would do and shows its answer as the list of consequences - the trades
 * it would close and what closing them comes to, the new balance, and what his
 * per-trade limit becomes on the new amount. Nothing has changed at that point.
 * Step two is the slide, and the screen says it is done only after the server
 * has said so, in the numbers the server sent. A refusal ("prices are 41
 * seconds old", "resets are paused") is shown as the server wrote it and the
 * account is left as it was.
 *
 * The presets are the design's (Rs 10,000, Rs 25,000, Rs 1,00,000) plus the
 * largest amount the api allows, each shown only if the api's range and step
 * allow it. No amount here is invented: the api checks every one again.
 */

const DESIGN_PRESETS_RUPEES = [10_000, 25_000, 100_000];

type Stage =
  | { name: 'idle' }
  | { name: 'asking' }
  | { name: 'preview'; preview: ResetPreview; amountRupees: number }
  | { name: 'resetting'; preview: ResetPreview; amountRupees: number }
  | { name: 'done'; done: ResetDone };

/** Whole rupees from integer paise, by moving the point as text. Null if not whole. */
function wholeRupees(paise: string): number | null {
  if (!/^[1-9]\d*00$/.test(paise)) return null;
  const rupees = Number(paise.slice(0, -2));
  return Number.isSafeInteger(rupees) ? rupees : null;
}

const CHIP =
  'min-h-11 rounded-full border px-4 text-sm font-semibold transition-colors disabled:opacity-60';

export function PaperReset({
  startingPaise,
  allowed,
}: {
  startingPaise: string;
  allowed: PaperAccountSettings['allowed'];
}) {
  const router = useRouter();
  const [stage, setStage] = useState<Stage>({ name: 'idle' });
  const [error, setError] = useState<string | null>(null);
  const [understood, setUnderstood] = useState(false);
  const initial = wholeRupees(startingPaise);
  const min = wholeRupees(allowed.minPaise);
  const max = wholeRupees(allowed.maxPaise);
  const step = wholeRupees(allowed.stepPaise);
  const [amount, setAmount] = useState<string>(initial === null ? '' : String(initial));
  const [custom, setCustom] = useState(false);

  if (initial === null || min === null || max === null || step === null) {
    return (
      <p role="alert" className="text-amber mt-3 text-sm">
        The reset amounts could not be read, so the reset is not offered.
      </p>
    );
  }

  const fits = (r: number) => r >= min && r <= max && r % step === 0;
  const presets = [...DESIGN_PRESETS_RUPEES, max].filter(
    (r, i, all) => fits(r) && all.indexOf(r) === i,
  );
  const typed = /^[1-9]\d*$/.test(amount) ? Number(amount) : null;
  const chosen = typed !== null && fits(typed) ? typed : null;
  const busy = stage.name === 'asking' || stage.name === 'resetting';

  function choose(rupees: number | 'custom') {
    setError(null);
    setUnderstood(false);
    setStage({ name: 'idle' });
    if (rupees === 'custom') {
      setCustom(true);
      return;
    }
    setCustom(false);
    setAmount(String(rupees));
  }

  async function ask() {
    if (chosen === null) return;
    setError(null);
    setUnderstood(false);
    setStage({ name: 'asking' });
    const result = await previewPaperReset(chosen);
    if (result.ok) {
      setStage({ name: 'preview', preview: result.value, amountRupees: chosen });
    } else {
      setError(result.message);
      setStage({ name: 'idle' });
    }
  }

  async function confirm(preview: ResetPreview, amountRupees: number) {
    setError(null);
    setStage({ name: 'resetting', preview, amountRupees });
    const result = await confirmPaperReset(amountRupees, understood);
    if (result.ok) {
      setStage({ name: 'done', done: result.value });
      router.refresh();
    } else {
      setError(result.message);
      setStage({ name: 'preview', preview, amountRupees });
    }
  }

  if (stage.name === 'done') {
    return (
      <div
        role="status"
        className="bg-protected-bg border-protected-line rounded-card mt-3 flex flex-col gap-1 border px-4 py-3 text-sm"
      >
        <b>
          You&rsquo;re starting again with <MoneyText paise={stage.done.startingPaise} whole />.
        </b>
        <p className="text-fg-2 text-[13px]">
          {stage.done.positionsClosed === 0
            ? 'No open trades were closed.'
            : `${stage.done.positionsClosed} open trade${stage.done.positionsClosed === 1 ? ' was' : 's were'} closed. They're in your history.`}{' '}
          <Link href="/positions" className="text-link hover:text-link-hover">
            See Positions
          </Link>
        </p>
      </div>
    );
  }

  const shown = stage.name === 'preview' || stage.name === 'resetting' ? stage : null;
  const amountPaise = chosen === null ? null : `${chosen}00`;

  return (
    <div className="mt-3 flex flex-col gap-3">
      <div role="radiogroup" aria-label="Starting amount" className="flex flex-wrap gap-2">
        {presets.map((r) => {
          const on = !custom && chosen === r;
          return (
            <button
              key={r}
              type="button"
              role="radio"
              aria-checked={on}
              disabled={busy}
              onClick={() => choose(r)}
              className={cn(
                CHIP,
                on ? 'bg-fg border-fg text-white' : 'border-line-faint hover:bg-hover text-fg',
              )}
            >
              <MoneyText paise={`${r}00`} whole />
            </button>
          );
        })}
        <button
          type="button"
          role="radio"
          aria-checked={custom}
          disabled={busy}
          onClick={() => choose('custom')}
          className={cn(
            CHIP,
            custom ? 'bg-fg border-fg text-white' : 'border-line-faint hover:bg-hover text-fg',
          )}
        >
          Custom
        </button>
      </div>

      {custom ? (
        <div>
          <label htmlFor="reset-amount" className="text-fg-2 block text-[13px]">
            Your amount, in rupees
          </label>
          <input
            id="reset-amount"
            name="reset-amount"
            inputMode="numeric"
            value={amount}
            disabled={busy}
            placeholder="e.g. 50000"
            onChange={(event) => {
              setAmount(event.target.value.replace(/[^\d]/g, ''));
              setStage({ name: 'idle' });
              setError(null);
            }}
            className="rounded-control border-line-faint bg-high text-fg num mt-1 min-h-11 w-48 border px-3 text-sm"
          />
          <span
            className={cn(
              'mt-1 block text-xs',
              typed !== null && chosen === null ? 'text-down' : 'text-fg-3',
            )}
          >
            Between <MoneyText paise={allowed.minPaise} whole /> and{' '}
            <MoneyText paise={allowed.maxPaise} whole />, in steps of{' '}
            <MoneyText paise={allowed.stepPaise} whole />.
          </span>
        </div>
      ) : null}

      {shown === null ? (
        <div>
          <button
            type="button"
            disabled={chosen === null || busy}
            onClick={() => void ask()}
            className="border-line-strong text-fg hover:bg-hover min-h-11 rounded-full border px-5 text-sm font-semibold disabled:opacity-60"
          >
            {stage.name === 'asking' ? (
              'Checking…'
            ) : amountPaise === null ? (
              'Pick an amount first'
            ) : (
              <>
                See what starting again with <MoneyText paise={amountPaise} whole /> does
              </>
            )}
          </button>
          <p className="text-fg-3 mt-1.5 text-xs">Nothing changes until you slide.</p>
        </div>
      ) : (
        <div className="flex flex-col gap-3" role="group" aria-label="Confirm starting again">
          <div className="border-warn-line bg-warn-bg rounded-card border px-4 py-3 text-sm">
            <b>This can&rsquo;t be undone.</b> If you start again with{' '}
            <MoneyText paise={shown.preview.newPaise} whole />:
            <ul className="text-fg-2 mt-2 flex list-disc flex-col gap-1 pl-5 text-[13px]">
              {shown.preview.openPositions.length === 0 ? (
                <li>You have no open trades, so nothing closes.</li>
              ) : (
                <li>
                  Your {shown.preview.openPositions.length} open trade
                  {shown.preview.openPositions.length === 1 ? '' : 's'} close at the live price,
                  coming to <MoneyText paise={shown.preview.resultPaise} />:
                  <ul className="mt-1 flex flex-col gap-0.5">
                    {shown.preview.openPositions.map((p) => (
                      <li key={p.label} className="flex gap-3">
                        <span>{p.label}</span>
                        <MoneyText paise={p.resultPaise} />
                      </li>
                    ))}
                  </ul>
                </li>
              )}
              <li>Any order still waiting to fill is cancelled.</li>
              <li>
                Your balance goes back to <MoneyText paise={shown.preview.newPaise} whole />.
                {shown.preview.perTradeAfterPaise === null ? null : (
                  <>
                    {' '}
                    Your limits resize to match: the most you can lose on one trade becomes{' '}
                    <MoneyText paise={shown.preview.perTradeAfterPaise} whole />.
                  </>
                )}
              </li>
              <li>Your past trades stay in your history and your export.</li>
            </ul>
          </div>
          {shown.preview.needsPositionConfirm ? (
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={understood}
                disabled={busy}
                onChange={(event) => setUnderstood(event.target.checked)}
              />
              I understand these trades close.
            </label>
          ) : null}
          {error === null ? null : (
            <p role="alert" className="text-down text-[13px]">
              Not reset. {error}
            </p>
          )}
          <SlideToConfirm
            label={stage.name === 'resetting' ? 'Starting again…' : 'Slide to start again'}
            disabled={busy || (shown.preview.needsPositionConfirm && !understood)}
            disabledReason={
              shown.preview.needsPositionConfirm && !understood
                ? 'Tick the box first: these trades close.'
                : undefined
            }
            onConfirm={() => void confirm(shown.preview, shown.amountRupees)}
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-fg-3 text-xs">Only your slide resets the account.</span>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setError(null);
                setStage({ name: 'idle' });
              }}
              className="text-fg-2 min-h-11 px-2 text-sm underline-offset-2 hover:underline disabled:opacity-60"
            >
              Keep my account as it is
            </button>
          </div>
        </div>
      )}
      {shown === null && error !== null ? (
        <p role="alert" className="text-down text-[13px]">
          Not reset. {error}
        </p>
      ) : null}
    </div>
  );
}
