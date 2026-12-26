import { MoneyText } from '@fortitude/ui';

import { Badge, CARD_LIFT, Label } from './bits';
import { daysLeft, istParts } from '../../lib/agent-calendar';
import { marketName } from '../../lib/api/decode/agent';

import type { MandateCurrent, MandateDefaults } from '../../lib/wire/agent';

/**
 * "Your signed mandate" (S22): what the agent may do right now, from
 * `GET /v1/agent/mandate`'s `current`, drawn as the design's mandate card.
 *
 * Every limit is the one he signed, in rupees from code. A limit the server did
 * not send is left out rather than filled from the defaults. The approval line
 * is fixed text: Q18 (DECISIONS D8) leaves the agent one mode.
 *
 * Changing a limit is a new signature, on the "Switch it on" tab, so there is
 * no separate "narrow" panel here. Left out, because no endpoint does it: the
 * design's "End now" (STOP pauses the agent from any screen) and the used-so-far
 * bars under daily and total loss.
 */

function when(iso: string | null): string | null {
  if (iso === null) return null;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  const p = istParts(at);
  return `${p.weekday} ${p.date}, ${p.time}`;
}

export function CurrentMandate({
  mandate,
  current,
  now,
  onChange,
}: {
  mandate: MandateDefaults;
  current: MandateCurrent;
  /** The render's clock, from the server, so the count never reads time during render. */
  now: Date;
  onChange: () => void;
}) {
  const names = mandate.eventTypes
    .filter((t) => current.eventTypes.includes(t.kind))
    .map((t) => t.name);
  const signed = when(current.signedAt);
  const ends = when(current.expiresAt);
  const days = daysLeft(current.signedAt, current.expiresAt, now);
  // The api calls a mandate in force 'signed' (the stand-in says 'active'). One
  // word decides the badge, the count and the button, so they cannot disagree:
  // a mandate that is not in force shows no "days left".
  const inForce = current.status === 'signed' || current.status === 'active';
  const active = inForce && days !== null;
  const endedWord =
    current.status === 'breached'
      ? 'Stopped'
      : current.status === 'superseded'
        ? 'Replaced'
        : 'Ended';

  return (
    <section id="agent-mandate" aria-labelledby="mandate-h" className={CARD_LIFT}>
      <div className="flex items-center justify-between gap-2">
        <h2 id="mandate-h">
          <Label>Your signed mandate</Label>
        </h2>
        {active ? <Badge tone="safe">● Signed</Badge> : <Badge>{endedWord}</Badge>}
      </div>

      {!active || days === null ? (
        <p className="mt-2.5 text-[22px] font-bold">
          {endedWord === 'Stopped'
            ? 'It has stopped'
            : endedWord === 'Replaced'
              ? 'A newer one replaced it'
              : 'It has ended'}
        </p>
      ) : (
        <>
          <p className="money mt-2.5 text-[28px] leading-none">
            <span className="num">{days.left}</span> day{days.left === 1 ? '' : 's'} left
          </p>
          <div aria-hidden="true" className="mb-1.5 mt-2.5 flex gap-[3px]">
            {Array.from({ length: days.total }, (_, i) => (
              <i
                key={i}
                className={`h-1.5 flex-1 rounded-full ${i < days.total - days.left ? 'bg-line' : 'bg-kisa'}`}
              />
            ))}
          </div>
        </>
      )}
      {signed === null && ends === null ? null : (
        <p className="text-fg-3 text-[13px]">
          {signed === null ? null : <>Signed {signed}</>}
          {signed !== null && ends !== null ? ' · ' : null}
          {ends === null ? null : <>ends {ends}</>}
        </p>
      )}

      <dl className="m-0 mt-3.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-[9px] text-sm">
        <dt className="text-fg-3">Markets</dt>
        <dd className="m-0 text-right font-semibold">
          {current.instruments.map(marketName).join(', ') || '—'}
        </dd>
        <dt className="text-fg-3">Events</dt>
        <dd className="m-0 text-right font-semibold">{names.join(', ') || '—'}</dd>
        {current.budgetPaise === null ? null : (
          <>
            <dt className="text-fg-3">Budget</dt>
            <dd className="m-0 text-right font-semibold">
              <MoneyText paise={current.budgetPaise} whole />
            </dd>
          </>
        )}
        {current.perTradePaise === null ? null : (
          <>
            <dt className="text-fg-3">Most it can lose on one trade</dt>
            <dd className="m-0 text-right font-semibold">
              <MoneyText paise={current.perTradePaise} whole />
            </dd>
          </>
        )}
        {current.dailyLossPaise === null ? null : (
          <>
            <dt className="text-fg-3">Most it can lose in a day</dt>
            <dd className="m-0 text-right font-semibold">
              <MoneyText paise={current.dailyLossPaise} whole />
            </dd>
          </>
        )}
        {current.totalLossPaise === null ? null : (
          <>
            <dt className="text-fg-3">Most it can lose in total</dt>
            <dd className="m-0 text-right font-semibold">
              <MoneyText paise={current.totalLossPaise} whole />
              {current.budgetPaise === null ? null : (
                <span className="text-fg-3 block text-xs font-medium">
                  of the agent&rsquo;s <MoneyText paise={current.budgetPaise} whole /> budget
                </span>
              )}
            </dd>
          </>
        )}
        {current.maxLeverage === null ? null : (
          <>
            <dt className="text-fg-3">Most leverage</dt>
            <dd className="num m-0 text-right font-semibold">{current.maxLeverage}x</dd>
          </>
        )}
        {current.openPositions === null || current.tradesPerDay === null ? null : (
          <>
            <dt className="text-fg-3">Open at once · trades a day</dt>
            <dd className="num m-0 text-right font-semibold">
              {current.openPositions} · {current.tradesPerDay}
            </dd>
          </>
        )}
        <dt className="text-fg-3">Approval</dt>
        <dd className="m-0 text-right font-semibold">You confirm each one</dd>
      </dl>

      <div className="mt-4 flex flex-wrap gap-2.5">
        <button
          type="button"
          onClick={onChange}
          className="rounded-control border-line-strong hover:bg-hover min-h-11 border px-[18px] text-sm font-semibold"
        >
          {active ? 'Change it' : 'Sign a new one'}
        </button>
      </div>
      <p className="text-fg-3 mt-2.5 text-[13px]">
        Any change is a new signature. STOP, at the top of every screen, pauses the agent at once.
      </p>
    </section>
  );
}
