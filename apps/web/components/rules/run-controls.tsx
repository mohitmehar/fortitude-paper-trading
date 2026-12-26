'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { Callout, Pill } from '@fortitude/ui';

import { BrowserApiError, pauseRule, resumeRule } from '../../lib/api/browser';
import type { RunStatus } from '../../lib/wire/rules';

/**
 * Pause or resume one of his rules (P3: "Pausing stops new entries; stops
 * stay").
 *
 * Which button shows comes from the server's `run_status`, never from this
 * component's guess, and after either answer the page is refreshed so the
 * status on screen is the one the server now holds. A refusal (409: "That rule
 * is not running.") is shown in the server's words.
 */
export function RunControls({ ruleId, status }: { ruleId: string; status: RunStatus }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);

  async function act() {
    if (busy) return;
    setBusy(true);
    setRefusal(null);
    try {
      const done = status === 'running' ? await pauseRule(ruleId) : await resumeRule(ruleId);
      setMessage(done.message);
      router.refresh();
    } catch (error) {
      setRefusal(
        error instanceof BrowserApiError && error.detail !== undefined
          ? error.detail
          : 'That did not go through. Try again.',
      );
    } finally {
      setBusy(false);
    }
  }

  const running = status === 'running';
  return (
    <section
      aria-label="This rule on paper"
      className={`rounded-kisa flex flex-col gap-3 border p-4 ${
        status === 'running' ? 'border-protected-line bg-protected-bg' : 'border-line bg-raised'
      }`}
    >
      <div className="flex flex-wrap items-center gap-3">
        <span className={`size-2.5 rounded-full ${running ? 'bg-gain' : 'bg-amber-bright'}`} />
        <div className="min-w-0 flex-1">
          <p className="font-display text-base font-semibold">
            {running ? 'Running on paper' : 'Paused'}
          </p>
          <p className="text-fg-2 text-[13px]">
            {running
              ? 'It trades the way you chose when you switched it on.'
              : 'No new trades until you resume it.'}
          </p>
        </div>
        <Pill tone="neutral">Paper</Pill>
        <button
          type="button"
          onClick={() => void act()}
          disabled={busy}
          className="rounded-control border-line-strong bg-high hover:bg-hover min-h-11 border px-5 text-sm font-medium disabled:opacity-50"
        >
          {busy ? 'One moment…' : running ? 'Pause' : 'Resume'}
        </button>
      </div>
      <p className="text-fg-3 text-[13px]">
        Pausing a rule stops new trades. Stops on open trades always stay, and an open trade still
        closes by its own exit rule.
      </p>
      {message === null ? null : (
        <p role="status" className="text-sm">
          {message}
        </p>
      )}
      {refusal === null ? null : <Callout tone="warning">{refusal}</Callout>}
    </section>
  );
}
