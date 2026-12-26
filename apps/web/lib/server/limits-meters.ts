/**
 * K1's meters, worked out on the server so no rupee arithmetic reaches the
 * browser (`tests/screen-guards.test.ts`).
 *
 * Pure. Each meter pairs one limit (by id) with today's use of it from
 * `/v1/limits`' `today` block, which reads exactly what the engine's risk
 * context counts. A limit with no use to measure gets no meter rather than a
 * guessed one.
 *
 * The two open-risk meters read `/v1/positions`: the engine's own "if every
 * stop hit" total against what today's limit still allows, and the biggest
 * single trade's loss at its stop against the per-trade limit. Both are absent
 * when that read failed or any open position's figure is unknown: an honest
 * blank, never a zero.
 */

import type { LimitMeters, LimitsResponse, Meter } from '../wire/trust';

function meter(used: bigint, limit: bigint): Meter | undefined {
  if (limit <= 0n) return undefined;
  const pct = (used * 100n) / limit;
  const left = limit - used;
  return {
    pct: Number(pct > 100n ? 100n : pct < 0n ? 0n : pct),
    left: String(left > 0n ? left : 0n),
  };
}

function countOf(value: string | undefined): bigint | null {
  const m = value === undefined ? null : /^(\d+)$/.exec(value.trim());
  return m === null ? null : BigInt(m[1]!);
}

const WHOLE = /^-?\d+$/;

/** What `/v1/positions` says, reduced to what the meters need. */
export interface OpenRiskInput {
  /** `at_risk_if_all_stops_hit_paise`; null when any position's loss is unknown. */
  atRiskPaise: string | null;
  /** Each open position's loss at its stop (positive is a loss), or null when unknown. */
  lossesAtStopPaise: (string | null)[];
}

export function limitMeters(data: LimitsResponse, open: OpenRiskInput | null = null): LimitMeters {
  const by = (id: string) => data.accountLimits.find((l) => l.id === id);
  const out: LimitMeters = {};
  const today = data.today;
  if (today !== undefined) {
    const money = (id: string, used: string) => {
      const p = by(id)?.paise;
      return p === undefined ? undefined : meter(BigInt(used), BigInt(p));
    };
    const counted = (id: string, used: number) => {
      const n = countOf(by(id)?.value);
      return n === null ? undefined : meter(BigInt(used), n);
    };
    out.day = money('day', today.lossPaise);
    out.accountDay = money('account_day', today.accountLossPaise);
    out.total = money('total', today.totalLossPaise);
    out.open = counted('open', today.openPositions);
    out.trades = counted('trades', today.entriesToday);
  }
  if (open === null) return out;

  const day = by('day')?.paise;
  if (open.atRiskPaise !== null && WHOLE.test(open.atRiskPaise) && day !== undefined) {
    const atRisk = BigInt(open.atRiskPaise);
    const lost = today === undefined ? 0n : BigInt(today.lossPaise);
    const left = BigInt(day) - lost;
    const room = left > 0n ? left : 0n;
    const m = meter(atRisk, room) ?? { pct: atRisk > 0n ? 100 : 0, left: '0' };
    out.openRisk = { ...m, paise: String(atRisk), roomPaise: String(room) };
  }

  const perTrade = by('per_trade')?.paise;
  const losses = open.lossesAtStopPaise;
  if (
    perTrade !== undefined &&
    losses.length > 0 &&
    losses.every((l): l is string => l !== null && WHOLE.test(l))
  ) {
    const biggest = losses.map((l) => BigInt(l)).reduce((a, b) => (b > a ? b : a));
    const shown = biggest > 0n ? biggest : 0n;
    const m = meter(shown, BigInt(perTrade));
    if (m !== undefined) out.biggestTrade = { ...m, paise: String(shown) };
  }
  return out;
}
