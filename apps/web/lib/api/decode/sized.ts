/**
 * `POST /v1/cards/sized`, decoded without trust: everything but the card,
 * which `decodeCard` reads on its own.
 *
 * The real contract (`SizedCardOut` in `services/api/fortitude_api/
 * schemas_trade.py`): capital_paise, leverage, position_paise,
 * target_multiple, stop_pct, target_pct, stop_hit, target_reached and
 * choices. A count the engine sent is shown as it came; a malformed one makes
 * the whole answer unreadable, so no number on the screen is a guess.
 */

import type { PastDays, SizedResponse, TargetMultiple } from '../../contracts';

type Rec = Record<string, unknown>;

const PCT = /^\d+(?:\.\d+)?$/;
const PAISE = /^\d+$/;

function rec(value: unknown): Rec | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Rec)
    : null;
}

function whole(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function paise(value: unknown): string | null {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0) return String(value);
  return typeof value === 'string' && PAISE.test(value) ? value : null;
}

function pct(value: unknown): string | null {
  return typeof value === 'string' && PCT.test(value) ? value : null;
}

function multiple(value: unknown): TargetMultiple | null {
  return value === '1.5' || value === '2' || value === '3' ? value : null;
}

/** One past-days count. Null when it does not read as the contract says. */
export function decodePastDays(value: unknown): PastDays | null {
  const r = rec(value);
  if (r === null) return null;
  const days = whole(r.days_requested);
  const found = whole(r.days_found);
  const at = pct(r.pct);
  if (days === null || found === null || at === null || days === 0) return null;
  if (r.status === 'not_enough_history') {
    const message = typeof r.message === 'string' && r.message !== '' ? r.message : null;
    if (message === null) return null;
    return { kind: 'not_enough_history', daysFound: found, days, message, pct: at };
  }
  if (r.status !== 'ok') return null;
  const count = whole(r.count);
  if (count === null || count > found || found !== days) return null;
  return { kind: 'known', count, days, pct: at };
}

export type SizedExtras = Omit<SizedResponse, 'preview'>;

export function decodeSizedExtras(body: unknown): SizedExtras | null {
  const r = rec(body);
  if (r === null) return null;
  const choices = rec(r.choices);
  const leverage = whole(r.leverage);
  const capital = paise(r.capital_paise);
  const position = paise(r.position_paise);
  const target = multiple(r.target_multiple);
  const stopPct = pct(r.stop_pct);
  const targetPct = r.target_pct === null ? undefined : pct(r.target_pct);
  const stopHit = decodePastDays(r.stop_hit);
  const reached = r.target_reached === null ? null : decodePastDays(r.target_reached);
  if (
    choices === null ||
    leverage === null ||
    leverage < 1 ||
    leverage > 5 ||
    capital === null ||
    position === null ||
    target === null ||
    stopPct === null ||
    targetPct === null ||
    stopHit === null ||
    (r.target_reached !== null && reached === null)
  ) {
    return null;
  }
  const min = paise(choices.capital_min_paise);
  const max = paise(choices.capital_max_paise);
  const step = paise(choices.capital_step_paise);
  const defaultCapital = paise(choices.default_capital_paise);
  const defaultLeverage = whole(choices.default_leverage);
  if (
    min === null ||
    max === null ||
    step === null ||
    defaultCapital === null ||
    defaultLeverage === null ||
    defaultLeverage < 1 ||
    defaultLeverage > 5
  ) {
    return null;
  }
  return {
    capitalPaise: capital,
    leverage,
    positionPaise: position,
    targetMultiple: target,
    stopPct,
    targetPct,
    stopHit,
    targetReached: reached,
    choices: {
      capitalMinPaise: min,
      capitalMaxPaise: max,
      capitalStepPaise: step,
      defaultCapitalPaise: defaultCapital,
      defaultLeverage,
    },
  };
}
