import { cn } from './cn';
import { GOOD_DAY_HUNDREDTHS, hundredthsToText, ODDS_WINDOW_DAYS } from './leverage-ladder-math';
import { MoneyText } from './money-text';

/**
 * What the red bar knows. There is no "guess" member on purpose: a count is
 * either measured on past days or it is not shown.
 */
export type LadderOdds =
  | { kind: 'known'; hits: number; windows: number }
  | { kind: 'loading' }
  | { kind: 'unknown'; reason: 'not_enough_history' | 'unavailable' };

export interface LadderRow {
  level: number;
  /** "0.50" - hundredths of a percent, already floored. */
  stopPctText: string;
  /** Rounded down to the rupee when shown. */
  goodDayPaise: bigint;
  odds: LadderOdds;
  allowed: boolean;
  /** Why a row cannot be picked. */
  reason?: string;
}

export interface LeverageLadderProps {
  rows: readonly LadderRow[];
  /** The same on every row; rounded UP to the rupee when shown. */
  lossPaise: bigint;
  side: 'buy' | 'sell';
  /** The picked level, or null before he has picked. */
  selected: number | null;
  onSelect: (level: number) => void;
  className?: string;
}

const GOOD_DAY_TEXT = hundredthsToText(GOOD_DAY_HUNDREDTHS);

function oddsWords(odds: LadderOdds): string {
  if (odds.kind === 'known') {
    return `${odds.hits} of ${odds.windows} days reached the stop`;
  }
  if (odds.kind === 'loading') return `Checking the last ${ODDS_WINDOW_DAYS} days`;
  return odds.reason === 'not_enough_history'
    ? 'Odds not known yet: not enough price history'
    : 'Odds not known yet: they could not be loaded';
}

/**
 * The leverage step: one button per leverage, worst first (5x at the top).
 *
 * Every figure is rupees (rule 1). The red bar exists only when a real count
 * does; otherwise the row says plainly that the odds are not known yet and
 * draws nothing in their place. Colour is never the only carrier: each bar has
 * its figure beside it and the button's name spells all of it out.
 *
 * Nothing here is amber and nothing is AI-filled. Colours are tokens only, so
 * the component follows whatever theme the page sets.
 */
export function LeverageLadder({
  rows,
  lossPaise,
  side,
  selected,
  onSelect,
  className,
}: LeverageLadderProps) {
  const ordered = [...rows].sort((a, b) => b.level - a.level);
  const biggestDay = ordered.reduce((m, r) => (r.goodDayPaise > m ? r.goodDayPaise : m), 1n);
  const direction = side === 'buy' ? 'below' : 'above';

  return (
    <div className={cn('flex min-w-0 flex-col gap-3', className)}>
      <ul className="flex flex-col gap-2" aria-label="Leverage, most leverage first">
        {ordered.map((row) => {
          const isSelected = selected === row.level;
          const known = row.odds.kind === 'known' ? row.odds : null;
          // A bar width, not a figure the trader acts on.
          const redPct =
            known !== null && known.windows > 0
              ? Math.min(100, Math.round((known.hits / known.windows) * 100))
              : 0;
          const greenPct = Number((row.goodDayPaise * 100n) / biggestDay);
          return (
            <li key={row.level}>
              <button
                type="button"
                aria-pressed={isSelected}
                disabled={!row.allowed}
                onClick={() => onSelect(row.level)}
                className={cn(
                  'rounded-section flex min-h-11 w-full flex-col gap-2 border px-3 py-3 text-left',
                  isSelected ? 'border-link bg-info-bg' : 'border-line-strong bg-high',
                  row.allowed ? 'cursor-pointer' : 'cursor-not-allowed opacity-60',
                )}
              >
                <span className="flex items-start justify-between gap-3">
                  <span className="flex min-w-0 flex-col">
                    <span className="num text-2xl font-semibold leading-none">{row.level}x</span>
                    <span className="text-fg-2 mt-1 text-xs">
                      stop {row.stopPctText}% {direction}
                    </span>
                  </span>
                  <span className="flex shrink-0 flex-col items-end text-right">
                    <MoneyText
                      paise={lossPaise}
                      whole
                      round="up"
                      tone="down"
                      className="text-base font-semibold"
                    />
                    <span className="text-fg-3 text-xs">lost if the stop is hit</span>
                  </span>
                </span>

                {known !== null ? (
                  <>
                    <span className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="bg-line relative h-2 min-w-0 flex-1 overflow-hidden rounded-full"
                      >
                        <span
                          data-bar="red"
                          className="bg-risk absolute inset-y-0 left-0 rounded-full"
                          style={{ width: `${redPct}%` }}
                        />
                      </span>
                      <span
                        className="num text-down w-24 shrink-0 text-right text-xs"
                        data-odds={row.odds.kind}
                      >
                        {`${known.hits} of ${known.windows}`}
                      </span>
                    </span>

                    <span className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="bg-line relative h-2 min-w-0 flex-1 overflow-hidden rounded-full"
                      >
                        <span
                          data-bar="green"
                          className="bg-gain absolute inset-y-0 left-0 rounded-full"
                          style={{ width: `${greenPct}%` }}
                        />
                      </span>
                      <MoneyText
                        paise={row.goodDayPaise}
                        whole
                        round="down"
                        signed
                        tone="up"
                        className="w-24 shrink-0 text-right text-xs"
                      />
                    </span>
                  </>
                ) : (
                  /* Both bars go, not only the red one. A bar invites a
                     comparison down the column, and when the red one cannot be
                     drawn the green one is left arguing on its own that more
                     leverage is better - which is the opposite of what this
                     screen exists to say. The figures stay; only the invitation
                     to compare half the picture goes. */
                  <span className="flex flex-col gap-1">
                    <span className="text-fg-2 text-xs" data-odds={row.odds.kind}>
                      {oddsWords(row.odds)}
                    </span>
                    <span className="flex flex-wrap items-baseline gap-x-2 text-xs">
                      <span className="text-fg-3">a day moving {GOOD_DAY_TEXT}% your way pays</span>
                      <MoneyText
                        paise={row.goodDayPaise}
                        whole
                        round="down"
                        signed
                        tone="up"
                        className="text-xs"
                      />
                    </span>
                  </span>
                )}

                <span className="sr-only">
                  {`${row.level}x. Stop ${row.stopPctText} percent ${direction}. ${oddsWords(row.odds)}. A day moving ${GOOD_DAY_TEXT} percent your way pays the green figure, if the trade is still open.`}
                </span>
                {row.allowed ? null : (
                  <span className="text-amber text-xs">{row.reason ?? 'Not available.'}</span>
                )}
              </button>
            </li>
          );
        })}
      </ul>

      <div className="text-fg-2 flex flex-col gap-2 text-xs leading-snug">
        <p>
          <span className="text-down font-medium">Red</span>: how many of the last{' '}
          {ODDS_WINDOW_DAYS} days moved far enough against you to reach the stop.{' '}
          <span className="text-up font-medium">Green</span>: what a day moving {GOOD_DAY_TEXT}%
          your way pays on the position that leverage carries.
        </p>
        <p>
          More leverage buys a bigger position from the same cover, so the stop that costs the same
          rupees sits closer in, and a closer stop is reached more often. The number of days that go
          your way does not change with leverage, only what each one pays.
        </p>
        <p>
          The green figure is what that day pays if the trade is still open. At a tight stop, many
          days that end up finish there only after dipping through the stop first, so the tight rows
          would collect it less often than the bar suggests.
        </p>
      </div>
    </div>
  );
}
