/**
 * The stop price that sits `stopHundredths` of a percent from the entry.
 *
 * Decimal strings in, decimal string out, BigInt in between. Rounded to the
 * tick AWAY from the entry: a slightly wider stop means the engine sizes a
 * slightly smaller position, so margin stays inside the cover and the 20%
 * spare is never eaten by rounding.
 */

const SCALE = 8;

function toScaled(text: string): bigint | null {
  const match = /^(\d+)(?:\.(\d+))?$/.exec(text);
  if (match === null) return null;
  const frac = (match[2] ?? '').padEnd(SCALE, '0');
  if (frac.length > SCALE) return null;
  return BigInt(match[1] + frac);
}

function fromScaled(value: bigint): string {
  const whole = value / 10n ** BigInt(SCALE);
  const rest = (value % 10n ** BigInt(SCALE)).toString().padStart(SCALE, '0').replace(/0+$/, '');
  return rest === '' ? whole.toString() : `${whole}.${rest}`;
}

export function stopPriceFor(
  entry: string,
  side: 'buy' | 'sell',
  stopHundredths: bigint,
  tickSize: string,
): string | null {
  const e = toScaled(entry);
  const tick = toScaled(tickSize);
  if (e === null || tick === null || tick <= 0n || stopHundredths <= 0n) return null;
  const move = (e * stopHundredths) / 10_000n;
  if (side === 'buy') {
    if (move >= e) return null;
    const raw = e - move;
    // Away from entry = down for a buy.
    const stop = (raw / tick) * tick;
    return stop > 0n ? fromScaled(stop) : null;
  }
  const raw = e + move;
  const stop = ((raw + tick - 1n) / tick) * tick;
  return fromScaled(stop);
}
