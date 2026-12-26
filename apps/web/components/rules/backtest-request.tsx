'use client';

import { useState } from 'react';

import { Callout } from '@fortitude/ui';

import { BrowserApiError, requestRuleBacktest } from '../../lib/api/browser';

/**
 * "Test it on history" for one version (`POST /v1/rules/{id}/backtest`).
 *
 * The api computes nothing - it queues the worker's `rule_backtest` - and the
 * answer is one sentence: testing now, or already asked for today. The results
 * land on this screen when the worker has stored them; nothing here invents a
 * progress figure in the meantime.
 */
export function BacktestRequest({
  ruleId,
  version,
  label = 'Test it on history',
}: {
  ruleId: string;
  version: number;
  label?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);

  async function ask() {
    if (busy) return;
    setBusy(true);
    setRefusal(null);
    try {
      setMessage((await requestRuleBacktest(ruleId, version)).message);
    } catch (error) {
      setRefusal(
        error instanceof BrowserApiError && error.detail !== undefined
          ? error.detail
          : 'That could not be asked for. Try again.',
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-2">
      {message === null ? (
        <button
          type="button"
          onClick={() => void ask()}
          disabled={busy}
          className="rounded-control bg-accent min-h-11 self-start px-5 text-sm font-medium text-white disabled:opacity-50"
        >
          {busy ? 'Asking…' : label}
        </button>
      ) : (
        <p role="status" className="text-sm">
          {message}
        </p>
      )}
      {refusal === null ? null : <Callout tone="warning">{refusal}</Callout>}
    </div>
  );
}
