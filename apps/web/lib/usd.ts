/**
 * Dollar prices sit one tap behind the rupees (rule 1), and when they show they
 * are at the instrument's tick, not the api's twelve decimals: "$3884.50555332"
 * is "$3884.51". The app's own instrument list has every tick at 0.01
 * (`lib/instruments.ts`), so that is the precision. Works on the digits as
 * text (no float), rounding half up; a price with fewer decimals is unchanged.
 */

const PLACES = 2;

export function usdPrice(value: string, places: number = PLACES): string {
  const m = /^(\d+)(?:\.(\d+))?$/.exec(value.trim());
  if (m === null) return value;
  const frac = m[2] ?? '';
  if (frac.length <= places) return value.trim();
  const scale = 10n ** BigInt(places);
  const digits = BigInt(m[1] + frac.slice(0, places).padEnd(places, '0'));
  const up = frac.charCodeAt(places) >= 53; // '5' and above
  const rounded = up ? digits + 1n : digits;
  const whole = rounded / scale;
  const part = (rounded % scale).toString().padStart(places, '0');
  return places === 0 ? String(whole) : `${whole}.${part}`;
}

/** Every "$123.456789" inside a sentence, at the tick. */
export function usdIn(text: string): string {
  return text.replace(/\$(\d+(?:\.\d+)?)/g, (_m, n: string) => `$${usdPrice(n)}`);
}
