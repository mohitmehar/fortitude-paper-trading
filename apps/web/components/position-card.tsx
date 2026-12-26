'use client';

import { useId, useState } from 'react';

import { LabelledRow, MoneyText, Pill, SlideToConfirm, type PillTone } from '@fortitude/ui';

import { NudgeList } from '@/components/nudge-list';
import { fetchNudges } from '@/lib/api/browser';
import { usdIn } from '@/lib/usd';
import type { NudgeWire } from '@/lib/contracts';
import { marketState } from '@/lib/market-state';
import type { Position, PositionStatus } from '@/lib/fixtures';

/**
 * One open position (O6, S25). Rupees first; contracts, leverage and dollar
 * prices behind a tap.
 *
 * Two behaviours here are rules rather than interface:
 *
 * - **Closing is never blocked.** A stale or paused price greys the figures and
 *   says how old they are, and the Close control stays live, because closing
 *   reduces risk (rule 11). The result is realised at the first fresh price.
 * - **Moving a stop away from the price fires the widening nudge** (T12);
 *   moving it towards the price does not. Nothing is blocked either way.
 *
 * Nothing on this card reaches an order engine yet: Close and the stop edit end
 * in a stand-in line that says so, because Module 2's engine is the only thing
 * allowed to create or change an order.
 */

const STATUS: Record<PositionStatus, { label: string; tone: PillTone }> = {
  protected: { label: 'Protected', tone: 'protected' },
  partly_filled: { label: 'Partly filled', tone: 'warning' },
  entry_open: { label: 'Entry open', tone: 'info' },
  closing: { label: 'Closing', tone: 'neutral' },
  stop_missing: { label: 'Stop missing', tone: 'danger' },
};

function Figure({
  label,
  paise,
  signed,
  note,
}: {
  label: string;
  paise: bigint;
  signed?: boolean;
  note?: string;
}) {
  return (
    <div>
      <dt className="text-fg-3 text-xs">{label}</dt>
      <dd className="m-0 text-[15px] font-medium">
        <MoneyText paise={paise} whole signed={signed} tone={paise < 0n ? 'down' : 'default'} />
      </dd>
      {note === undefined ? null : <p className="text-fg-3 text-xs">{note}</p>}
    </div>
  );
}

type Panel = 'none' | 'close' | 'stop' | 'target';

export function PositionCard({
  position,
  withActions,
}: {
  position: Position;
  withActions?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [panel, setPanel] = useState<Panel>('none');
  const [stop, setStop] = useState(position.stopPrice);
  const [nudges, setNudges] = useState<NudgeWire[]>([]);
  const [done, setDone] = useState<string | null>(null);
  const detailsId = useId();
  const stopId = useId();
  const status = STATUS[position.status];

  const state = marketState({ priceAgeMs: position.priceAgeMs, marketOpen: true });

  /** Away from the price for a long is lower; for a short it is higher. */
  const movingAway = (next: string): boolean => {
    const from = Number(position.stopPrice);
    const to = Number(next);
    const mark = Number(position.markPrice);
    if (!Number.isFinite(to) || !Number.isFinite(from) || !Number.isFinite(mark)) return false;
    return Math.abs(mark - to) > Math.abs(mark - from);
  };

  const submitStop = () => {
    if (!movingAway(stop)) {
      setNudges([]);
      setDone('Demo only: no stop was moved.');
      setPanel('none');
      return;
    }
    fetchNudges({
      instrument: position.instrumentId,
      side: position.direction === 'up' ? 'buy' : 'sell',
      maxLossPaise: (-position.ifStopPaise).toString(),
      source: 'manual',
      context: { wideningOpenStop: true },
    })
      .then((data) => setNudges(data.nudges))
      .catch(() => setNudges([]));
  };

  return (
    <article
      aria-label={`${position.instrument}, ${position.direction}`}
      className="rounded-card border-line-strong bg-raised border p-4"
    >
      <header className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold">
            {position.instrument}, {position.direction}
          </h3>
          <p className="text-fg-2 text-[13px] capitalize">{position.owner}</p>
        </div>
        <Pill tone={status.tone}>{status.label}</Pill>
      </header>
      {position.statusNote ? (
        <p className="text-amber mt-2 text-[13px]">{position.statusNote}</p>
      ) : null}
      {state.level === 'stale' || state.figuresStale ? (
        <p className="text-fg-3 mt-2 text-xs">{state.note}</p>
      ) : null}

      <dl className={`mt-3 grid grid-cols-3 gap-3 ${state.figuresStale ? 'opacity-60' : ''}`}>
        <Figure label="P&L now" paise={position.pnlNowPaise} signed />
        <Figure label="If the stop hits" paise={position.ifStopPaise} />
        <Figure label="At the target" paise={position.atTargetPaise} signed />
      </dl>
      <p className="text-fg-3 mt-1 text-xs">If the stop fills at its price.</p>

      <button
        type="button"
        aria-expanded={open}
        aria-controls={detailsId}
        onClick={() => setOpen((o) => !o)}
        className="text-link hover:text-link-hover mt-1 min-h-11 text-sm font-medium"
      >
        Details: contracts, leverage, $ prices {open ? '▴' : '▾'}
      </button>
      {open ? (
        <dl id={detailsId} className="rounded-section bg-high px-3 py-1">
          {position.details.map((d) => (
            <LabelledRow key={d.key} label={d.key} mono>
              {usdIn(d.value)}
            </LabelledRow>
          ))}
          <LabelledRow label="Funding paid" mono>
            <MoneyText paise={position.fundingPaidPaise} />
          </LabelledRow>
        </dl>
      ) : null}

      {done === null ? null : (
        <p role="status" className="text-up mt-3 text-[13px]">
          {done}
        </p>
      )}

      {withActions ? (
        <>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setPanel(panel === 'close' ? 'none' : 'close')}
              aria-expanded={panel === 'close'}
              className="rounded-control border-line-strong text-fg hover:bg-hover min-h-11 border px-4 text-sm"
            >
              Close
            </button>
            <button
              type="button"
              onClick={() => setPanel(panel === 'stop' ? 'none' : 'stop')}
              aria-expanded={panel === 'stop'}
              className="rounded-control border-line-strong text-fg hover:bg-hover min-h-11 border px-4 text-sm"
            >
              Edit stop
            </button>
            <button
              type="button"
              disabled
              title="The target edit arrives with the order engine"
              className="rounded-control border-line-strong text-fg-2 min-h-11 border px-4 text-sm disabled:opacity-60"
            >
              Edit target
            </button>
            {position.status === 'entry_open' || position.status === 'partly_filled' ? (
              <button
                type="button"
                onClick={() => setDone('Demo only: nothing was cancelled.')}
                className="rounded-control border-line-strong text-fg hover:bg-hover min-h-11 border px-4 text-sm"
              >
                Cancel entry
              </button>
            ) : null}
          </div>

          {panel === 'close' ? (
            <div className="rounded-section bg-high mt-3 px-3 py-3">
              <p className="text-fg-2 text-[13px]">Closing now would realise</p>
              <p className="text-[22px] font-semibold">
                <MoneyText
                  paise={position.closeResultPaise}
                  whole
                  signed
                  tone={position.closeResultPaise < 0n ? 'down' : 'up'}
                />
              </p>
              {state.figuresStale ? (
                <p className="text-fg-3 mb-2 text-xs">
                  {state.note}. The close goes through at the first fresh price.
                </p>
              ) : null}
              <div className="mt-2">
                <SlideToConfirm
                  label="Slide to close"
                  onConfirm={() => {
                    setDone('Demo only: nothing was closed.');
                    setPanel('none');
                  }}
                />
              </div>
            </div>
          ) : null}

          {panel === 'stop' ? (
            <div className="rounded-section bg-high mt-3 flex flex-col gap-2 px-3 py-3">
              <label htmlFor={stopId} className="text-fg-2 text-[13px]">
                Stop price ($)
              </label>
              <input
                id={stopId}
                inputMode="decimal"
                value={stop}
                onChange={(e) => setStop(e.target.value)}
                className="rounded-control border-line-strong bg-raised text-fg num min-h-11 border px-3 text-sm"
              />
              <p className="text-fg-3 text-xs">
                Moving it closer to the price is free. Moving it away shows you what that has cost
                before.
              </p>
              <button
                type="button"
                onClick={submitStop}
                className="rounded-control bg-link text-bg hover:bg-link-hover min-h-11 self-start px-4 text-sm font-semibold"
              >
                Move the stop
              </button>
              {nudges.length === 0 ? null : (
                <div className="flex flex-col gap-2">
                  <NudgeList nudges={nudges} onCancel={() => setPanel('none')} />
                </div>
              )}
            </div>
          ) : null}
        </>
      ) : null}
    </article>
  );
}
