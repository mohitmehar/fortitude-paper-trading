import Link from 'next/link';
import { connection } from 'next/server';

import { MoneyText, cn } from '@fortitude/ui';

import { LABEL } from '@/components/onboarding/styles';
import { soft } from '@/lib/server/soft';
import { calendarNoteFrom, type CalendarAnswer, type CalendarEventWire } from '@/lib/calendar';
import { istWhen, marketNames, upcomingEvents } from '@/lib/api/decode/home';
import { getHomeCalendar, getHomeInstruments, getMove24hBps } from '@/lib/api/home';
import { API_SYMBOL } from '@/lib/api/symbols';
import { formatBps } from '@/lib/format';
import { INSTRUMENTS } from '@/lib/instruments';

import { AssetMark } from './asset-mark';
import { Countdown } from './countdown';

/**
 * Markets (T6 and the eight tiles), every figure from the api:
 *
 * - the context card: the next events on the hand-curated calendar
 *   (`GET /v1/calendar`) with a live countdown, and whether New York is open
 *   with the time to its next open or close (`us_market`, from the api's
 *   market hours);
 * - each tile: the rupee price per unit the api sends (`mark_paise`), the
 *   24-hour move read from hourly closes as the chart's context strip reads
 *   it, whether it is open, and its next event.
 *
 * Tone is facts only (D6): an event is "for" a market, never said to move it.
 * The list of eight is the app's own catalogue, so the links are there even
 * when the api cannot be read; only what the api says goes missing.
 */

const US = new Set(['qqqx', 'spyx', 'nvdax', 'tslax', 'aaplx']);

export async function Markets() {
  await connection();
  const now = new Date();
  const [rows, calendar, moves] = await Promise.all([
    getHomeInstruments().catch(soft),
    getHomeCalendar().catch(soft),
    Promise.all(
      INSTRUMENTS.map((i) => {
        const symbol = API_SYMBOL[i.id];
        return symbol ? getMove24hBps(symbol).catch(soft) : Promise.resolve(null);
      }),
    ),
  ]);
  const bySymbol = new Map((rows ?? []).map((r) => [r.symbol, r]));
  const events = calendar === null ? [] : upcomingEvents(calendar, now);

  return (
    <section id="markets" aria-label="Markets">
      <div className="mb-3 mt-[34px] flex items-baseline justify-between gap-3">
        <h2 className="font-display text-[22px] font-bold tracking-[-0.01em]">Markets</h2>
        <span className="text-fg-3 text-sm">In rupees · live prices</span>
      </div>

      <MarketContext calendar={calendar} events={events} now={now} />

      {rows === null ? (
        <p className="text-fg-2 mb-3 text-sm">Prices couldn’t be read just now.</p>
      ) : null}

      <ul className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
        {INSTRUMENTS.map((i, index) => {
          const symbol = API_SYMBOL[i.id] ?? '';
          const row = bySymbol.get(symbol);
          const shut = row ? !row.marketOpen : false;
          const move = moves[index];
          const next = events.find((e) => e.instruments.includes(symbol));
          return (
            <li key={i.id}>
              <Link
                href={`/trade/chart/${i.id}`}
                className={cn(
                  'bg-raised border-line rounded-kisa-lg hover:shadow-lift flex h-full min-h-[132px] flex-col border p-3.5 transition hover:-translate-y-0.5',
                  shut && 'opacity-55',
                )}
              >
                <span className="flex items-start justify-between gap-2">
                  <span className="text-sm font-semibold">{shortName(i.plainName, i.id)}</span>
                  <AssetMark symbol={i.id} className="size-7 rounded-[9px] text-[11px]" />
                </span>
                {row?.markPaise ? (
                  <MoneyText
                    paise={row.markPaise}
                    whole
                    className="font-display mt-1.5 text-[19px] font-bold tracking-[-0.02em]"
                  />
                ) : (
                  <span className="text-fg-3 mt-1.5 text-sm">No live price</span>
                )}
                <span
                  className={cn(
                    'text-xs font-semibold',
                    shut || move === null ? 'text-fg-3' : move < 0 ? 'text-down' : 'text-up',
                  )}
                >
                  {shut ? (
                    shutLine(row?.shutNote ?? null, now)
                  ) : move === null ? (
                    row === undefined ? (
                      US.has(i.id) ? (
                        'US hours only'
                      ) : (
                        'Around the clock'
                      )
                    ) : (
                      'Open now'
                    )
                  ) : (
                    <>
                      <span aria-hidden="true">{move < 0 ? '▼ ' : '▲ '}</span>
                      {formatBps(move).replace(/^[+-]/, '')}
                      <span className="sr-only"> {move < 0 ? 'down' : 'up'} in 24 hours</span>
                    </>
                  )}
                </span>
                {next ? (
                  <span className="border-line text-fg-3 mt-auto border-t pt-[7px] text-[11px]">
                    Next: {next.title}, {istWhen(next.startsAt, now)}
                  </span>
                ) : null}
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function MarketContext({
  calendar,
  events,
  now,
}: {
  calendar: CalendarAnswer | null;
  events: CalendarEventWire[];
  now: Date;
}) {
  const [first, then] = events;
  const us = calendar?.usMarket ?? null;
  const usNext = us === null ? null : us.open ? us.nextCloseAt : us.nextOpenAt;
  const stale = calendar === null ? undefined : calendarNoteFrom(calendar, now);
  return (
    <div
      id="context"
      className="bg-raised border-line rounded-card grid gap-3 border px-[18px] py-3.5 sm:grid-cols-[1.4fr_1fr] sm:gap-0"
    >
      <div className="min-w-0">
        <div className={LABEL}>Next on the calendar</div>
        {calendar === null ? (
          <p className="text-fg-2 mt-1 text-sm">The calendar couldn’t be read just now.</p>
        ) : first === undefined ? (
          <p className="text-fg-2 mt-1 text-sm">
            {calendar.updatedAt === null || stale !== undefined
              ? 'Nothing entered for this week yet.'
              : 'Nothing scheduled in the next week.'}
          </p>
        ) : (
          <>
            <div className="mt-1 flex items-start justify-between gap-2.5">
              <div className="min-w-0">
                <b>{first.title}</b>
                <div className="text-fg-3 text-xs">
                  {istWhen(first.startsAt, now)}
                  {marketNames(first.instruments).length > 0
                    ? ` · for ${marketNames(first.instruments).join(', ')}`
                    : ''}
                </div>
              </div>
              <Countdown
                at={first.startsAt.toISOString()}
                className="font-display num shrink-0 text-lg font-bold tracking-[-0.01em]"
              />
            </div>
            {then ? (
              <div className="text-fg-3 mt-1.5 text-xs">
                Then: {then.title}, {istWhen(then.startsAt, now)}
                {marketNames(then.instruments).length > 0
                  ? ` · ${marketNames(then.instruments).join(', ')}`
                  : ''}
              </div>
            ) : null}
          </>
        )}
      </div>
      <div className="border-line min-w-0 border-t pt-3 sm:border-l sm:border-t-0 sm:pl-[18px] sm:pt-0">
        <div className={LABEL}>New York</div>
        {us === null ? (
          <p className="text-fg-2 mt-1 text-sm">Not known right now.</p>
        ) : (
          <div className="mt-1">
            <b className="flex items-center gap-1.5">
              <span
                aria-hidden="true"
                className={cn('size-2 rounded-full', us.open ? 'bg-gain' : 'bg-fg-3')}
              />
              {us.open ? 'Open' : 'Shut'}
            </b>
            {usNext ? (
              <div className="text-fg-3 text-xs">
                {us.open ? 'Shuts' : 'Opens'} {istWhen(usNext, now)} ·{' '}
                <Countdown at={usNext.toISOString()} short />
              </div>
            ) : null}
          </div>
        )}
        <div className="text-fg-3 mt-1.5 text-xs">
          {stale ?? 'Calendar checked by hand each week.'}
        </div>
      </div>
    </div>
  );
}

/**
 * "Opens Today 8:00 pm" from the api's "Shut for new trades. Next open:
 * 2026-11-17 20:00 IST"; any other note is shown as the api wrote it.
 */
function shutLine(note: string | null, now: Date): string {
  if (note === null) return 'Shut';
  const m = /Next open: (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}) IST/.exec(note);
  if (m === null) return note;
  const at = new Date(`${m[1]}T${m[2]}:00+05:30`);
  return Number.isNaN(at.getTime()) ? note : `Opens ${istWhen(at, now)}`;
}

/** The tile's short name: "Silver", "S&P 500", without the tracker note. */
function shortName(plain: string, id: string): string {
  return plain.replace(/\s*\(tracks [^)]*\)$/, '') || id;
}
