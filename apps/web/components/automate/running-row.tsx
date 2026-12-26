import Link from 'next/link';

import { Pill } from '@fortitude/ui';

import type { RunAutonomy } from '../../lib/wire/trust';
import { AssetBadge } from './asset-badge';
import { istDay } from './dates';
import { RunActions } from './run-actions';

/**
 * One run on Automate's "Running now": how it trades, when it last looked,
 * what it last decided, and the trade it is asking about when there is one.
 *
 * Every sentence and time is the server's. The agent has no controls here: it
 * is run from its own screen and always asks.
 */
const MADE_BY: Record<RunAutonomy['kind'], string> = {
  rules: 'You wrote it',
  strategy: 'Fortitude tested it',
  agent: 'Event agent',
};

export function RunningRow({ run }: { run: RunAutonomy }) {
  const paused = run.paused !== undefined;
  // Off, with its trade still open: `checkLine` says so, and there is nothing to control.
  const ended = run.ended === true;
  return (
    <li className="rounded-kisa border-line bg-raised flex flex-col gap-3 border p-3">
      <div className="flex items-center gap-3">
        <AssetBadge
          instrument={run.instrument.split(',')[0]?.trim() ?? run.instrument}
          className="size-9"
        />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold">{run.name}</span>
          <span className="text-fg-3 block text-xs">
            {MADE_BY[run.kind]} · {run.instrument}
          </span>
        </span>
        {ended ? (
          <Pill tone="neutral">Ended</Pill>
        ) : paused ? (
          <Pill tone="warning">Paused</Pill>
        ) : (
          <Pill tone="protected">Running</Pill>
        )}
      </div>
      {run.kind === 'agent' ? null : (
        <>
          <div className="text-fg-2 flex flex-col gap-1 text-[13px]">
            {run.modeLabel === undefined ? null : (
              <p>
                <b className="text-fg">{run.modeLabel}</b>
                {run.endsAt && !ended ? ` · ends ${istDay(run.endsAt)}` : ''}
              </p>
            )}
            {run.paused === undefined ? null : <p className="text-amber">{run.paused.reason}</p>}
            {run.checkLine === undefined ? null : <p>{run.checkLine}</p>}
            {run.lastSignal === undefined ? null : (
              <p>
                <span className="text-fg-3">Last signal, {istDay(run.lastSignal.at)}:</span>{' '}
                {run.lastSignal.line}
              </p>
            )}
          </div>
          {ended || run.waiting === undefined ? null : (
            <Link
              href={`/automate/review/${encodeURIComponent(run.waiting.signalId)}`}
              prefetch={false}
              aria-label={`Review trade from ${run.name}`}
              className="rounded-control bg-accent hover:bg-accent-deep shadow-go inline-flex min-h-12 items-center justify-center px-5 text-[15px] font-semibold text-white"
            >
              Review trade
            </Link>
          )}
          {ended ? null : <RunActions runId={run.id} name={run.name} paused={paused} />}
        </>
      )}
    </li>
  );
}
