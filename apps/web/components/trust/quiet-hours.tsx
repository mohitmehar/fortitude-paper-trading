'use client';

import { useState, useSyncExternalStore } from 'react';

import { saveQuietHours } from '../../lib/api/actions';
import type { QuietHours } from '../../lib/wire/trust';

/**
 * Quiet hours, set here and in settings — both write the same field (N2).
 *
 * Half-hour steps, and the window may cross midnight, which 23:00 to 07:00
 * does. The comparison that decides whether an alert is held is a time-of-day
 * compare in IST on the server; this control only stores the two ends.
 *
 * What it changes: alerts that are not critical are stored rather than pushed,
 * and an approval card inside the window does not sound and expires as missed.
 * The screen says that, because it is the part he will be surprised by.
 *
 * **"Saved" means the server said so.** A change is sent the moment it is made;
 * the line under the pickers shows "Saving…" while it is in flight, and then
 * either the times the server stored or the server's own sentence for why it
 * would not. On a refusal the pickers go back to the last times the server
 * confirmed, so what is on screen is never a setting nobody holds.
 */

const STEPS = Array.from({ length: 48 }, (_, index) => {
  const hour = String(Math.floor(index / 2)).padStart(2, '0');
  return `${hour}:${index % 2 === 0 ? '00' : '30'}`;
});

type Status =
  | { state: 'idle' }
  | { state: 'saving' }
  | { state: 'saved'; at: QuietHours }
  | { state: 'failed'; message: string };

const noSubscribe = () => () => {};

export function QuietHoursControl({ initial }: { initial: QuietHours }) {
  // False in the server render and until this control has hydrated. A change
  // made before then is replayed by React after it resets the select to the
  // server's times, so it would save the old times as if they were the new
  // ones. The pickers stay off until that cannot happen.
  const hydrated = useSyncExternalStore(
    noSubscribe,
    () => true,
    () => false,
  );
  // What the server holds, as far as this page knows.
  const [confirmed, setConfirmed] = useState<QuietHours>(initial);
  const [shown, setShown] = useState<QuietHours>(initial);
  const [status, setStatus] = useState<Status>({ state: 'idle' });

  async function change(part: 'from' | 'to', value: string) {
    const next = { ...shown, [part]: value };
    setShown(next);
    setStatus({ state: 'saving' });
    const result = await saveQuietHours(next.from, next.to);
    if (result.ok) {
      setConfirmed(result.value);
      setShown(result.value);
      setStatus({ state: 'saved', at: result.value });
    } else {
      setShown(confirmed);
      setStatus({ state: 'failed', message: result.message });
    }
  }

  return (
    <div className="rounded-card border-line-strong bg-raised border p-4">
      <h2 className="text-base font-semibold">Quiet hours</h2>
      <p className="text-fg-2 mb-3 mt-1 text-[13px]">
        Between these times, India time, nothing sounds. A stop being hit, a limit, a forced close
        and a feed outage still come through — those always do. A trade waiting for you does not
        sound, and it expires if you are asleep; you will find it under Missed.
      </p>
      <div className="flex flex-wrap items-end gap-4">
        <div>
          <label htmlFor="quiet-from" className="text-fg-2 block text-[13px]">
            From
          </label>
          <select
            id="quiet-from"
            name="quiet-from"
            value={shown.from}
            disabled={!hydrated || status.state === 'saving'}
            onChange={(event) => void change('from', event.target.value)}
            className="rounded-control border-line-faint bg-high text-fg num mt-1 min-h-11 border px-3 text-sm"
          >
            {STEPS.map((step) => (
              <option key={step} value={step}>
                {step}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="quiet-to" className="text-fg-2 block text-[13px]">
            To
          </label>
          <select
            id="quiet-to"
            name="quiet-to"
            value={shown.to}
            disabled={!hydrated || status.state === 'saving'}
            onChange={(event) => void change('to', event.target.value)}
            className="rounded-control border-line-faint bg-high text-fg num mt-1 min-h-11 border px-3 text-sm"
          >
            {STEPS.map((step) => (
              <option key={step} value={step}>
                {step}
              </option>
            ))}
          </select>
        </div>
        {status.state === 'saving' ? (
          <p role="status" className="text-fg-2 text-[13px]">
            Saving…
          </p>
        ) : null}
        {status.state === 'saved' ? (
          <p role="status" className="text-fg-2 text-[13px]">
            Saved: quiet from <span className="num">{status.at.from}</span> to{' '}
            <span className="num">{status.at.to}</span> India time.
          </p>
        ) : null}
        {status.state === 'failed' ? (
          <p role="alert" className="text-down text-[13px]">
            Not saved. {status.message}
          </p>
        ) : null}
      </div>
    </div>
  );
}
