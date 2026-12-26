'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

import { switchRun, type RunAction } from '../../lib/api/actions';

/**
 * Pause, resume or switch off one strategy or rule, from Automate.
 *
 * Which of Pause and Resume shows comes from the server's answer, and the page
 * is read again after each one, so the state on screen is the one the server
 * holds. Switching off ends the run, so it asks once more. A refusal is shown
 * in the server's words. None of these touches an open trade or its stop.
 */
const BUTTON =
  'border-line-strong bg-raised hover:bg-hover inline-flex min-h-11 items-center justify-center rounded-full border px-4 text-sm font-semibold disabled:opacity-50';

export function RunActions({
  runId,
  name,
  paused,
}: {
  runId: string;
  name: string;
  paused: boolean;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);

  // Asking swaps the buttons, so the keyboard's place moves with them.
  const keep = useRef<HTMLButtonElement>(null);
  const off = useRef<HTMLButtonElement>(null);
  const asked = useRef(false);
  useEffect(() => {
    if (asking) keep.current?.focus();
    else if (asked.current) off.current?.focus();
    asked.current = asking;
  }, [asking]);

  async function act(action: RunAction) {
    if (busy) return;
    setBusy(true);
    setMessage(null);
    setRefusal(null);
    const result = await switchRun(runId, action);
    setBusy(false);
    setAsking(false);
    if (result.ok) setMessage(result.value.message);
    else setRefusal(result.message);
    // Also after a refusal: "It is already running" means this page is behind.
    router.refresh();
  }

  return (
    <div className="flex flex-col gap-2">
      {asking ? (
        <div
          role="group"
          aria-label={`Switch off ${name}?`}
          className="bg-high rounded-kisa flex flex-col gap-2 p-3"
        >
          <p className="text-fg-2 text-[13px]">
            <b className="text-fg">Switch off {name}?</b> It makes no new trades. A trade it already
            has keeps its stop and still closes by its own exit rule.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void act('switch-off')}
              className={BUTTON}
            >
              {busy ? 'One moment…' : 'Yes, switch it off'}
            </button>
            <button
              ref={keep}
              type="button"
              disabled={busy}
              onClick={() => setAsking(false)}
              className={BUTTON}
            >
              Keep it on
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            aria-label={`${paused ? 'Resume' : 'Pause'} ${name}`}
            onClick={() => void act(paused ? 'resume' : 'pause')}
            className={BUTTON}
          >
            {busy ? 'One moment…' : paused ? 'Resume' : 'Pause'}
          </button>
          <button
            ref={off}
            type="button"
            disabled={busy}
            aria-label={`Switch off ${name}`}
            onClick={() => {
              setMessage(null);
              setRefusal(null);
              setAsking(true);
            }}
            className={BUTTON}
          >
            Switch off
          </button>
        </div>
      )}
      {message === null ? null : (
        <p role="status" className="text-fg-2 text-[13px]">
          {message}
        </p>
      )}
      {refusal === null ? null : (
        <p role="alert" className="text-amber text-[13px]">
          {refusal}
        </p>
      )}
    </div>
  );
}
