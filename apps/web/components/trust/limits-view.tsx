'use client';

import Link from 'next/link';
import { useMemo, type ReactNode } from 'react';

import { Callout, MoneyText, Pill, cn, type PillTone } from '@fortitude/ui';

// Direct paths, not the kisa index: the index re-exports the chat, which reads the api.
import { KisaFace } from '../kisa/face';
import { useKisa, type KisaTourStep } from '../kisa/kisa-provider';
import { ShowMeAround, useFirstVisitTour } from '../kisa/tour';
import { countdown } from '../../lib/chart/countdown';
import { TightenLimit } from '../limits/tighten-limit';
import { AGENT_OPEN } from '../../lib/agent-open';
import { CHECKS } from '../../lib/limits-copy';
import { istClock, istDayLabel } from '../../lib/news-view';
import { useNow } from '../../lib/use-now';

import type { LimitMeters, LimitsResponse, RunAutonomy, SignedLimit } from '../../lib/wire/trust';

/**
 * S27: his limits and how much of each today has used (K1), what is at risk
 * if every open stop hit, the revenge guards (K2), the eight checks in plain
 * words (K3) and how each run trades, his choice (D14), on the Kisa design
 * (`docs/design/kisa/limits.html`).
 *
 * This screen is what a `limit_or_guard_hit` push opens, so **nothing on it
 * approves, signs or widens anything** (rule 15). Its one write makes a limit
 * tighter (`TightenLimit`): two deliberate taps rather than the design's
 * slide, and the server refuses anything looser. A revenge guard offers no
 * control at all, because a guard can be tightened and never loosened.
 *
 * Today's use comes from `/v1/limits`' `today` block, which reads exactly what
 * the engine's risk context counts, so a meter here and a block there agree.
 */

const LABEL = 'text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]';
const CARD = 'rounded-card border-line-strong bg-raised shadow-card border p-5';

const KIND_LABELS: Record<RunAutonomy['kind'], string> = {
  strategy: 'Strategy',
  rules: 'Your plain-words rule',
  agent: 'Agent',
};

/** "5x" -> 5, "3" -> 3. Counts and a cap, never money. */
function count(value: string | undefined): number | null {
  if (value === undefined) return null;
  const m = /^(\d+)(?:\.\d+)?x?$/.exec(value.trim());
  return m === null ? null : Number(m[1]);
}

function state(pct: number, atLineIsFine = false): { tone: PillTone; text: string; ring: string } {
  if (pct >= 100 && !atLineIsFine) return { tone: 'danger', text: 'Full', ring: 'ring-risk/40' };
  if (pct >= 100) return { tone: 'warning', text: 'At the line', ring: 'ring-amber-bright/40' };
  if (pct >= 60) return { tone: 'warning', text: 'Getting close', ring: 'ring-amber-bright/40' };
  return { tone: 'protected', text: 'Room', ring: '' };
}

function Meter({ pct, risk = false }: { pct: number; risk?: boolean }) {
  return (
    <div className="bg-paper-2 mt-2.5 h-2 overflow-hidden rounded-full" aria-hidden="true">
      <i
        className={cn(
          'block h-full rounded-full',
          pct >= 100 ? 'bg-risk' : pct >= 60 ? 'bg-amber-bright' : risk ? 'bg-risk' : 'bg-kisa',
        )}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

function LimitCard({
  id,
  label,
  badge,
  say,
  figure,
  of,
  pct,
  note,
  risk,
}: {
  id?: string;
  label: string;
  badge?: { tone: PillTone; text: string; ring: string };
  say: ReactNode;
  figure?: ReactNode;
  of?: string;
  pct?: number;
  note?: ReactNode;
  risk?: boolean;
}) {
  return (
    <article
      id={id}
      aria-label={label}
      className={cn(CARD, 'flex flex-col gap-1.5', badge?.ring && `ring-2 ${badge.ring}`)}
    >
      <div className="flex items-center justify-between gap-2">
        <span className={LABEL}>{label}</span>
        {badge ? <Pill tone={badge.tone}>{badge.text}</Pill> : null}
      </div>
      <div className="text-fg-2 [&_b]:text-fg text-sm leading-snug">{say}</div>
      {figure === undefined ? null : (
        <div className="mt-1 flex items-baseline gap-2">
          <span
            className={cn('font-display text-2xl font-bold tracking-tight', risk && 'text-down')}
          >
            {figure}
          </span>
          {of ? <span className="text-fg-3 text-[13px]">{of}</span> : null}
        </div>
      )}
      {pct === undefined ? null : <Meter pct={pct} />}
      {note ? <div className="text-fg-3 mt-1 text-xs">{note}</div> : null}
    </article>
  );
}

function RunRow({ run }: { run: RunAutonomy }) {
  const kisa = useKisa();
  const agent = run.kind === 'agent';
  const automatic = run.approval === 'automatic';
  const mode = run.modeLabel ?? (automatic ? 'Places trades for you' : 'Asks you each time');
  return (
    <div
      id={`run-${run.id}`}
      className="border-line grid items-center gap-3 border-t py-4 first:border-t-0 md:grid-cols-[1.1fr_1.3fr_auto]"
    >
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <b>{run.name}</b>
          {run.ended === true ? <Pill tone="neutral">Ended</Pill> : null}
          {run.paused === undefined ? null : <Pill tone="warning">Paused</Pill>}
        </div>
        <div className="text-fg-3 text-xs">
          {KIND_LABELS[run.kind]} · {run.instrument}
        </div>
        <div className="mt-2">
          <Pill tone={automatic ? 'info' : 'neutral'}>{mode}</Pill>
        </div>
      </div>
      <div className="text-fg-2 flex flex-col gap-1.5 text-[13px]">
        {agent ? (
          <span>
            <b className="text-fg">You confirm each one, always.</b> {run.approvalNote}
          </span>
        ) : run.ended === true ? (
          <span>{run.checkLine ?? 'It makes no new trades.'}</span>
        ) : (
          <span>
            <b className="text-fg">You chose this when you switched it on.</b>{' '}
            {automatic
              ? 'It places paper trades inside the limits you signed.'
              : 'Nothing is placed until you slide.'}
          </span>
        )}
        {run.paused === undefined ? null : (
          <span className="text-amber">
            {run.paused.reason}
            {run.paused.until === null ? null : ` It starts again ${run.paused.until}.`}
          </span>
        )}
        <span className={run.missedCards > 0 ? 'text-amber' : 'text-fg-3'}>
          {run.missedCards === 0 ? (
            '0 missed cards'
          ) : (
            <>
              <span className="num">{run.missedCards}</span> card
              {run.missedCards === 1 ? '' : 's'} expired before you saw{' '}
              {run.missedCards === 1 ? 'it' : 'them'}.
            </>
          )}
        </span>
      </div>
      {run.missedCards > 0 ? (
        <Link
          href="/activity?filter=missed"
          className="border-line-faint hover:bg-hover inline-flex min-h-11 items-center justify-center rounded-full border px-4 text-sm font-semibold"
        >
          See missed cards
        </Link>
      ) : agent ? (
        <button
          type="button"
          onClick={() => kisa.point(`#run-${run.id}`, run.approvalNote, { yes: 'Got it' })}
          className="border-line-faint hover:bg-hover inline-flex min-h-11 items-center justify-center rounded-full border px-4 text-sm font-semibold"
        >
          Why always?
        </button>
      ) : run.ended === true ? null : (
        <Link
          href="/automate"
          className="border-line-faint hover:bg-hover inline-flex min-h-11 items-center justify-center rounded-full border px-4 text-sm font-semibold"
        >
          Pause or switch off
        </Link>
      )}
    </div>
  );
}

export interface LimitsViewProps {
  data: LimitsResponse;
  /** The US session, from the curated calendar. Null when it could not be read. */
  usMarket?: { open: boolean; nextOpenAt: string | null; nextCloseAt: string | null } | null;
  /** K1's meters, worked out on the server. Empty when the api sends no `today`. */
  meters?: LimitMeters;
}

export function LimitsView({ data, usMarket = null, meters = {} }: LimitsViewProps) {
  const nowMs = useNow();
  const by = (id: string): SignedLimit | undefined => data.accountLimits.find((l) => l.id === id);
  const perTrade = by('per_trade');
  const day = by('day');
  const accountDay = by('account_day');
  const total = by('total');
  const leverage = by('leverage');
  const open = by('open');
  const trades = by('trades');
  const keyed = data.accountLimits.some((l) => l.id !== undefined);
  const today = data.today;
  // Plain words for where these came from: the standard set, or his own change.
  const sourceNote =
    data.tightenedAt === null
      ? 'Standard limits'
      : // A plain date ("Thu 19 Nov"), the same on the server and in the browser.
        `You tightened them ${istDayLabel(data.tightenedAt, new Date(0))}, ${istClock(data.tightenedAt)}`;
  const canTighten = data.accountLimits.some((l) => l.tightenable && l.tightenMin !== undefined);

  const tour = useMemo<KisaTourStep[]>(
    () => [
      {
        el: '#lim-day',
        text: 'Each limit in plain words, with how much of it today has used. When one fills, new entries stop before they reach the market.',
      },
      {
        el: '#guards',
        text: 'Two guards for a bad day. They cover your own trades too, and they never touch a trade that is already open.',
      },
      {
        el: '#tighten',
        text: 'You can make a limit tighter any time, and it works from your next order. Loosening isn’t available in the beta, so it asks twice.',
      },
      {
        el: '#checks',
        text: 'The eight checks every order passes, twice. When one says no, you get one plain sentence, and it goes in your record.',
      },
      {
        el: '#ladder',
        text: 'You chose how each strategy and rule trades: it asks you each time, or it places trades for you inside these limits. Your agent always asks.',
      },
    ],
    [],
  );
  useFirstVisitTour('limits', tour);

  const openN = count(open?.value);
  const tradesN = count(trades?.value);
  const levN = count(leverage?.value);

  return (
    <div className="flex flex-col">
      <section className="mt-2 flex items-start gap-4">
        <span className="hidden sm:block">
          <KisaFace size={56} />
        </span>
        <div>
          <p className={LABEL}>Your limits</p>
          <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">
            The lines you drew, and how close you are today
          </h1>
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <Pill tone="protected">{sourceNote}</Pill>
            <Pill tone="neutral">Paper · Not real money</Pill>
            <ShowMeAround />
          </div>
        </div>
      </section>
      <p className="text-fg-2 mt-3 max-w-[720px] text-[15px]">
        Every order is checked against these twice: when the card is built, and again just before it
        goes out. You can make one tighter below. I can&rsquo;t change them, and neither can a
        strategy or the agent.
      </p>

      {data.pausedBanner === undefined ? null : (
        <Callout tone="warning" icon="clock" className="mt-4">
          {data.pausedBanner.reason}
          {data.pausedBanner.until === null
            ? null
            : ` It starts again ${data.pausedBanner.until}.`}{' '}
          Your open trades keep their stops.
        </Callout>
      )}

      <SectionHead
        title="Today against your limits"
        aside={
          today === undefined
            ? undefined
            : `Resets ${istClock(today.resetsAt)} IST${countdown(today.resetsAt, nowMs) ? `, ${countdown(today.resetsAt, nowMs)}` : ''}`
        }
      />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {perTrade?.paise === undefined ? null : (
          <LimitCard
            id="lim-trade"
            label="Each trade"
            badge={
              meters.biggestTrade
                ? state(meters.biggestTrade.pct, true)
                : { tone: 'protected', text: 'Sized to fit', ring: '' }
            }
            say={
              <>
                <b>
                  The most you&rsquo;ll lose on any one trade is{' '}
                  <MoneyText paise={perTrade.paise} whole />.
                </b>{' '}
                Size is worked out from your stop, so a stop hit costs no more, fees included.
              </>
            }
            figure={
              meters.biggestTrade ? (
                <MoneyText paise={meters.biggestTrade.paise} whole />
              ) : (
                <MoneyText paise={perTrade.paise} whole />
              )
            }
            of={meters.biggestTrade ? 'biggest open trade, at its stop' : 'a trade, at most'}
            pct={meters.biggestTrade?.pct}
            note={perTrade.note}
          />
        )}
        {day?.paise === undefined ? null : (
          <LimitCard
            id="lim-day"
            label="Today’s losses"
            badge={meters.day ? state(meters.day.pct) : undefined}
            say={
              <>
                <b>
                  If today&rsquo;s losses reach <MoneyText paise={day.paise} whole />, new entries
                  pause until 05:30 IST.
                </b>{' '}
                Open trades keep their stops.
              </>
            }
            figure={today ? <MoneyText paise={today.lossPaise} whole /> : undefined}
            of={today ? 'lost today' : undefined}
            pct={meters.day?.pct}
            note={
              meters.day ? (
                <>
                  <MoneyText paise={meters.day.left} whole /> of room left today. {day.note}
                </>
              ) : (
                day.note
              )
            }
            risk={today !== undefined && today.lossPaise !== '0'}
          />
        )}
        {meters.openRisk === undefined ? null : (
          <LimitCard
            id="lim-risk"
            label="Open risk now"
            badge={state(meters.openRisk.pct, true)}
            say={
              meters.openRisk.paise === '0' ? (
                <b>
                  Nothing is at risk right now: you have no open trades with a loss at their stop.
                </b>
              ) : (
                <>
                  <b>
                    If every stop hit: <MoneyText paise={meters.openRisk.paise} whole /> of the{' '}
                    <MoneyText paise={meters.openRisk.roomPaise} whole /> today&rsquo;s limit still
                    allows.
                  </b>{' '}
                  Fees and funding included.
                </>
              )
            }
            figure={<MoneyText paise={meters.openRisk.paise} whole />}
            of="if every stop hit"
            pct={meters.openRisk.pct}
            note={
              meters.openRisk.pct >= 100 ? (
                'Every stop hitting would use up today’s limit. New entries would pause; open trades keep their stops.'
              ) : (
                <>
                  <MoneyText paise={meters.openRisk.left} whole /> to spare even then.
                </>
              )
            }
          />
        )}
        {open === undefined || openN === null ? null : (
          <LimitCard
            id="lim-open"
            label="Open trades"
            badge={meters.open ? state(meters.open.pct) : undefined}
            say={
              <>
                <b>At most {openN} trades open at once.</b> Closing one frees a place.
              </>
            }
            figure={today ? <span className="num">{today.openPositions}</span> : undefined}
            of={today ? `of ${openN} open` : undefined}
            pct={meters.open?.pct}
            note={
              meters.open
                ? meters.open.left === '0'
                  ? 'Full. A new entry would be blocked.'
                  : `${meters.open.left} free.`
                : undefined
            }
          />
        )}
        {trades === undefined || tradesN === null ? null : (
          <LimitCard
            id="lim-count"
            label="Trades today"
            badge={meters.trades ? state(meters.trades.pct) : undefined}
            say={
              <>
                <b>At most {tradesN} new trades a day.</b> The count resets at 05:30 IST.
              </>
            }
            figure={today ? <span className="num">{today.entriesToday}</span> : undefined}
            of={today ? `of ${tradesN} today` : undefined}
            pct={meters.trades?.pct}
            note={
              meters.trades
                ? meters.trades.left === '0'
                  ? 'Used up. New entries wait until 05:30 IST.'
                  : `${meters.trades.left} left today.`
                : undefined
            }
          />
        )}
        {total?.paise === undefined ? null : (
          <LimitCard
            id="lim-total"
            label="Total losses"
            badge={meters.total ? state(meters.total.pct) : undefined}
            say={
              <>
                <b>
                  If you lose <MoneyText paise={total.paise} whole /> in total, new trades stop.
                </b>{' '}
                Closing a trade and your stops always work.
              </>
            }
            figure={today ? <MoneyText paise={today.totalLossPaise} whole /> : undefined}
            of={today ? 'lost on closed trades, ever' : undefined}
            pct={meters.total?.pct}
            note={total.note}
          />
        )}
        {accountDay?.paise === undefined ? null : (
          <LimitCard
            id="lim-acct"
            label="Whole account, today"
            badge={meters.accountDay ? state(meters.accountDay.pct) : undefined}
            say={
              <>
                <b>
                  If the whole account loses <MoneyText paise={accountDay.paise} whole /> in a day,
                  everything pauses:
                </b>{' '}
                you, strategies and agents.
              </>
            }
            figure={today ? <MoneyText paise={today.accountLossPaise} whole /> : undefined}
            of={today ? 'lost today, everything together' : undefined}
            pct={meters.accountDay?.pct}
            note={`${accountDay.note} It sits above every other limit.`}
            risk={today !== undefined && today.accountLossPaise !== '0'}
          />
        )}
        {leverage === undefined || levN === null ? null : (
          <LimitCard
            id="lim-lev"
            label="Leverage"
            say={
              <>
                <b>Never more than {levN}x leverage</b>, set on every order. Lower if the forced
                close would sit too near your stop.
              </>
            }
            figure={<span className="num">{levN}x</span>}
            of="the cap"
            note={leverage.note}
          />
        )}
        <LimitCard
          id="lim-hours"
          label="Market hours"
          badge={
            usMarket === null
              ? undefined
              : usMarket.open
                ? { tone: 'protected', text: 'New York open', ring: '' }
                : { tone: 'warning', text: 'New York shut', ring: '' }
          }
          say={
            <>
              <b>No new silver, oil or US-stock entries while New York is shut.</b> No new gold
              entries at weekends. Closing and stops always work.
            </>
          }
          figure={
            usMarket === null ? undefined : usMarket.open ? (
              usMarket.nextCloseAt ? (
                <span className="num">{istClock(usMarket.nextCloseAt)}</span>
              ) : undefined
            ) : usMarket.nextOpenAt ? (
              <span className="num">{istClock(usMarket.nextOpenAt)}</span>
            ) : undefined
          }
          of={
            usMarket === null
              ? undefined
              : usMarket.open
                ? 'New York closes, IST'
                : 'New York opens, IST'
          }
          note="One owner per market: a strategy, an agent or you, never two at once."
        />
      </div>

      {keyed ? null : (
        <section className={cn(CARD, 'mt-4')} aria-label="Your limits">
          <dl className="m-0">
            {data.accountLimits.map((l) => (
              <div
                key={l.label}
                className="border-line flex flex-wrap justify-between gap-2 border-b py-2 last:border-b-0"
              >
                <dt className="text-fg-2 text-sm">{l.label}</dt>
                <dd className="num m-0 text-sm font-semibold">
                  {l.paise === undefined ? l.value : <MoneyText paise={l.paise} whole />}
                </dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      <SectionHead title="Guards for a bad day" aside="They cover your own trades too" />
      <div id="guards" className="grid gap-4 md:grid-cols-2">
        {data.guards.map((guard) => (
          <LimitCard
            key={guard.id}
            id={`guard-${guard.id}`}
            label={guard.name}
            badge={
              guard.state === 'active'
                ? { tone: 'warning', text: 'Holding now', ring: 'ring-amber-bright/40' }
                : { tone: 'protected', text: 'Clear', ring: '' }
            }
            say={<b>{guard.description}</b>}
            note={guard.activeNote ?? 'Open trades and their stops are never touched by this.'}
          />
        ))}
      </div>
      <p className="text-fg-2 mt-3 text-[13px]">
        These two are always on and can&rsquo;t be loosened. They never touch a trade that is
        already open or its stop.
      </p>

      <SectionHead title="Tighten a limit" aside="Works from your next order" />
      <section id="tighten" className={CARD} aria-label="Tighten a limit">
        <p className="text-fg-2 mb-4 text-sm">{data.tightenOnlyNote}</p>
        {canTighten ? (
          <TightenLimit limits={data.accountLimits} />
        ) : (
          <p className="text-fg-2 text-sm">
            Every limit you can tighten here is already as tight as it goes.
          </p>
        )}
      </section>

      <SectionHead
        title="What we check before every order"
        aside="At the card, and again just before it goes out"
      />
      <section id="checks" className={CARD} aria-label="What we check before every order">
        <p className="text-fg-2 mb-3 text-sm">
          Under all of them sits one rule: <b className="text-fg">no stop, no order.</b> Every trade
          carries a stop that watches the live mark price. If the stop can&rsquo;t be placed, the
          entry is cancelled.
        </p>
        <ol className="m-0 flex list-none flex-col gap-2.5 p-0">
          {CHECKS({
            perTrade: perTrade?.paise,
            day: day?.paise,
            total: total?.paise,
            leverage: levN,
            open: openN,
            trades: tradesN,
          }).map((c, i) => (
            <li key={i} className="grid grid-cols-[26px_1fr] gap-2.5 text-sm">
              <span className="bg-kisa-soft text-kisa-deep size-[26px] rounded-full text-center text-xs font-bold leading-[26px]">
                {i + 1}
              </span>
              <span className="text-fg-2 [&_b]:text-fg">{c}</span>
            </li>
          ))}
        </ol>
      </section>

      <SectionHead title="How each one trades" aside="A trade nobody answers expires" />
      <section id="ladder" className={CARD} aria-label="How each one trades">
        <p className="text-fg-2 mb-1 text-[13px]">
          When you switch on a strategy or a rule, you choose: it{' '}
          <b className="text-fg">asks you</b> each time, or it{' '}
          <b className="text-fg">places trades for you</b> inside the limits you signed. Both pass
          the same checks and always have a stop. The agent always asks. A trade nobody answers
          expires and is counted as missed.
        </p>
        {data.runs.length === 0 ? (
          <p className="text-fg-2 border-line mt-3 border-t pt-3 text-sm">
            Nothing is running for you yet. When you switch on{' '}
            {AGENT_OPEN ? 'a strategy, a rule or the agent' : 'a strategy or a rule'}, it shows here
            with how it trades.
          </p>
        ) : (
          data.runs.map((run) => <RunRow key={run.id} run={run} />)
        )}
        <div className="bg-high rounded-kisa text-fg-2 mt-3 px-4 py-3 text-sm">
          <b className="text-fg">
            {data.runs.some((r) => r.approval === 'automatic' && r.ended !== true)
              ? 'Something places trades for you.'
              : 'Everything asks you first.'}
          </b>{' '}
          To change how one trades, switch it off on{' '}
          <Link href="/automate" className="text-link hover:text-link-hover">
            Automate
          </Link>{' '}
          and, once any trade it has open is closed, switch it on again with the other choice. One
          tap on STOP, at the top of every screen, stops new trades from all of these and leaves
          your stops where they are.
        </div>
      </section>
      <p className="text-fg-3 mt-3.5 text-[13px]">
        Not sure why something opened or closed? Your{' '}
        <Link href="/activity" className="text-link hover:text-link-hover">
          activity
        </Link>{' '}
        has every step of every order.
      </p>
    </div>
  );
}

function SectionHead({ title, aside }: { title: string; aside?: string }) {
  return (
    <div className="mb-3 mt-8 flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="text-xl font-bold">{title}</h2>
      {aside ? <span className="text-fg-3 text-[13px]">{aside}</span> : null}
    </div>
  );
}
