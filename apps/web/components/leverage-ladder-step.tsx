'use client';

import { useEffect, useMemo, useState } from 'react';

import {
  Callout,
  availableMarginPaise,
  LeverageLadder,
  ladderFigures,
  ODDS_WINDOW_DAYS,
  type LadderOdds,
  type LadderRow,
} from '@fortitude/ui';

import { fetchLeverageContext, fetchStopOdds } from '@/lib/api/browser';
import type { LeverageContextResponse, Side } from '@/lib/contracts';

/**
 * Leverage variant D: the ladder.
 *
 * The arithmetic lives in `@fortitude/ui` (`ladderFigures`). This component only
 * gathers its inputs: which levels are allowed (the leverage context), and the
 * real past-days count for each row's stop (the stop-odds endpoint). The
 * context's own `odds` is never read - it is fixture-backed, and the ladder's
 * red bar must come from measured history or not exist.
 *
 * Rows are 5x down to 2x. 1x is not offered in this design.
 */

const LEVELS = [5, 4, 3, 2] as const;

export interface LeverageLadderStepProps {
  instrument: string;
  side: Side;
  stop: string;
  entry?: string;
  maxLossPaise: string;
  /** The budget, in paise. Kept for the leverage-context call. */
  capitalPaise?: string;
  /** Paper account equity, in paise. With `inUsePaise`, gives the cover. */
  equityPaise?: string;
  /** Margin his other open trades already hold, in paise. */
  inUsePaise?: string;
  /**
   * The chosen margin mode. The ladder's own figures do not move with it - the
   * stop and the odds are the same either way, which is the toggle's whole
   * claim - but which levels are ALLOWED does, because a cross forced close
   * sits much further away. Without this the ladder greys out levels that cross
   * would permit, and contradicts the card beside it.
   */
  marginMode?: 'isolated' | 'cross';
  /** The level he picked, or null before he has. */
  selected: number | null;
  onSelect: (level: number, stopHundredths: bigint) => void;
}

function parsePaise(text: string | undefined): bigint | null {
  return text !== undefined && /^\d+$/.test(text) ? BigInt(text) : null;
}

export function LeverageLadderStep({
  instrument,
  side,
  stop,
  entry,
  maxLossPaise,
  capitalPaise,
  equityPaise,
  inUsePaise,
  marginMode = 'isolated',
  selected,
  onSelect,
}: LeverageLadderStepProps) {
  const [context, setContext] = useState<LeverageContextResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [answers, setAnswers] = useState<{ key: string; odds: Record<number, LadderOdds> }>({
    key: '',
    odds: {},
  });

  const equity = parsePaise(equityPaise);
  const inUse = parsePaise(inUsePaise);
  const risk = parsePaise(maxLossPaise);

  // One rule for this money, shared with the engine. Falls back to nothing
  // rather than to the old 80%-of-budget figure: a second rule quietly
  // producing a near-miss number is exactly what this replaced.
  const cover = equity === null ? null : availableMarginPaise(equity, inUse ?? 0n);

  // Allowed levels. Keyed on the inputs the context really depends on; the
  // stop moves when a row is picked and must not re-ask.
  useEffect(() => {
    let live = true;
    fetchLeverageContext({
      instrument,
      side,
      stop,
      entry,
      maxLossPaise,
      capitalPaise,
      variant: 'D',
      marginMode,
    })
      .then((data) => {
        if (live) setContext(data);
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
    };
    // `stop` is deliberately left out: see above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instrument, side, entry, maxLossPaise, capitalPaise, marginMode]);

  const figures = useMemo(
    () =>
      cover === null || risk === null
        ? []
        : LEVELS.map((level) => ladderFigures(cover, risk, level)).filter(
            (f): f is NonNullable<typeof f> => f !== null,
          ),
    [cover, risk],
  );

  const oddsKey = figures.map((f) => `${f.level}:${f.stopPctText}`).join('|');
  useEffect(() => {
    let live = true;
    for (const f of figures) {
      fetchStopOdds(instrument, {
        side,
        stopDistancePct: f.stopPctText,
        windowDays: ODDS_WINDOW_DAYS,
      }).then((answer) => {
        if (live)
          setAnswers((prev) => ({
            key: oddsKey,
            odds: { ...(prev.key === oddsKey ? prev.odds : {}), [f.level]: answer },
          }));
      });
    }
    return () => {
      live = false;
    };
    // `oddsKey` stands for `figures`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instrument, side, oddsKey]);

  if (failed) {
    return (
      <section aria-label="Leverage" className="panel p-4">
        <Callout tone="warning">
          The leverage choices could not be loaded. Try again shortly.
        </Callout>
      </section>
    );
  }
  if (cover === null || risk === null || figures.length === 0) {
    return (
      <section aria-label="Leverage" className="panel p-4">
        <Callout tone="warning">
          Leverage cannot be shown without your account figures and a loss limit.
        </Callout>
      </section>
    );
  }
  if (context === null) {
    return (
      <section aria-label="Leverage" className="panel p-4">
        <p className="text-fg-3 text-[13px]">Working out your levels…</p>
      </section>
    );
  }
  if (context.blocked !== undefined) {
    return (
      <section aria-label="Leverage" className="panel p-4">
        <Callout tone="warning">{context.blocked}</Callout>
      </section>
    );
  }

  const rows: LadderRow[] = figures.map((f) => {
    const gate = context.levels.find((l) => l.level === f.level);
    return {
      level: f.level,
      stopPctText: f.stopPctText,
      goodDayPaise: f.goodDayPaise,
      odds: (answers.key === oddsKey ? answers.odds[f.level] : undefined) ?? { kind: 'loading' },
      allowed: gate?.allowed ?? false,
      reason: gate?.reason,
    };
  });
  const stops = new Map(figures.map((f) => [f.level, f.stopHundredths]));

  return (
    <section aria-label="Leverage" className="panel p-4">
      <h2 className="text-sm font-semibold">Pick your leverage</h2>
      <p className="text-fg-2 mb-3 mt-1 text-[13px]">
        Each row risks the same rupees. More leverage puts the stop closer.
      </p>
      <LeverageLadder
        rows={rows}
        lossPaise={risk}
        side={side}
        selected={selected}
        onSelect={(level) => {
          const hundredths = stops.get(level);
          if (hundredths !== undefined) onSelect(level, hundredths);
        }}
      />
    </section>
  );
}
