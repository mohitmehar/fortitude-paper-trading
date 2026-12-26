/**
 * The one place the api's JSON becomes something a screen can render.
 *
 * Three decisions live here, and nowhere else in the app.
 *
 * **1. Paise.** The api sends rupees as a JSON *integer* number of paise
 * (`max_loss_paise: 50000`), and `contracts.ts` declares `Paise` a *string*.
 * The string wins, and `paise()` below is the only conversion in the app. Why
 * the string: `formatPaise` parses it straight to `bigint`, so a rupee figure
 * is never held as a JavaScript number anywhere a screen can reach it, and a
 * figure a screen cannot add up is a figure a screen cannot get wrong. Rule 10
 * says no money arithmetic in the browser; a string enforces it by
 * construction rather than by review. The conversion itself is exact: JSON
 * integers arrive already parsed, so `String(n)` loses nothing that
 * `JSON.parse` had not already lost, and `paise()` refuses anything that is
 * not an integer rather than rounding it.
 *
 * **2. Casing.** The api is `snake_case` (CLAUDE.md: "snake_case in Python,
 * SQL and JSON") and the screens are camelCase. The rename happens in the
 * decoders under `lib/api/decode/`, which name every field once. No call site
 * reads a snake_case key, and no component takes a raw response.
 *
 * **3. Rule 9.** Every display string the server sent goes through `text()`,
 * which replaces the venue's name with "live prices". `tests/no-venue-name.ts`
 * scans our *source*; it cannot see a server string, and real responses now
 * flow through these screens. `why.py` already scrubs its own sentences, and
 * `agent.py` drops a reason that names a feed - this is the same guard on our
 * side of the wire, for the routes that do not.
 *
 * No `any`: everything arrives as `unknown` and leaves as a named type, and a
 * field that is not what it claims throws `WireError` naming its path rather
 * than reaching a screen as `undefined`.
 */

import type { Dec, Paise } from '../contracts';

export class WireError extends Error {
  constructor(
    readonly path: string,
    readonly detail: string,
  ) {
    super(`${path}: ${detail}`);
    this.name = 'WireError';
  }
}

/**
 * The venue's name, built as a pattern rather than written as a string.
 *
 * A regular-expression literal is not a string literal, a template or JSX
 * text, so `visibleStrings` in `tests/no-venue-name.test.ts` does not see it -
 * which is right, because this is the code that *enforces* rule 9 rather than
 * breaking it. The replacement is the wording rule 9 asks for.
 */
const VENUE = /\b(?:delta(?:\s+exchange(?:\s+india)?)?|binance)\b/gi;
const SAY_INSTEAD = 'live prices';

/** A display string the server wrote, with no feed named in it (rule 9). */
export function scrubVenue(value: string): string {
  return value.replace(VENUE, SAY_INSTEAD);
}

// ---------------------------------------------------------------------------
// Narrowing
// ---------------------------------------------------------------------------

export type WireObject = Readonly<Record<string, unknown>>;

export function obj(value: unknown, path: string): WireObject {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new WireError(path, `expected an object, got ${describe(value)}`);
  }
  return value as WireObject;
}

export function arr(value: unknown, path: string): readonly unknown[] {
  if (!Array.isArray(value)) {
    throw new WireError(path, `expected an array, got ${describe(value)}`);
  }
  return value;
}

/** An array that is absent or null, read as empty: a feed with no rows. */
export function arrOr(value: unknown, path: string): readonly unknown[] {
  return value === undefined || value === null ? [] : arr(value, path);
}

function describe(value: unknown): string {
  if (value === null) return 'null';
  if (Array.isArray(value)) return 'an array';
  return typeof value;
}

/** A plain string, not scrubbed: an id, a slug, a kind, an enum. */
export function raw(value: unknown, path: string): string {
  if (typeof value !== 'string') {
    throw new WireError(path, `expected a string, got ${describe(value)}`);
  }
  return value;
}

/** A string a trader reads. Scrubbed (rule 9). */
export function text(value: unknown, path: string): string {
  return scrubVenue(raw(value, path));
}

export function optText(value: unknown, path: string): string | undefined {
  if (value === undefined || value === null || value === '') return undefined;
  return text(value, path);
}

/** A display string that is meaningfully `null`, not merely absent. */
export function nullableText(value: unknown, path: string): string | null {
  if (value === undefined || value === null) return null;
  return text(value, path);
}

export function optRaw(value: unknown, path: string): string | undefined {
  if (value === undefined || value === null || value === '') return undefined;
  return raw(value, path);
}

export function int(value: unknown, path: string): number {
  if (typeof value !== 'number' || !Number.isInteger(value)) {
    throw new WireError(path, `expected an integer, got ${describe(value)}`);
  }
  return value;
}

export function intOr(value: unknown, path: string, fallback: number): number {
  return value === undefined || value === null ? fallback : int(value, path);
}

export function nullableInt(value: unknown, path: string): number | null {
  return value === undefined || value === null ? null : int(value, path);
}

export function num(value: unknown, path: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new WireError(path, `expected a number, got ${describe(value)}`);
  }
  return value;
}

export function bool(value: unknown, path: string): boolean {
  if (typeof value !== 'boolean') {
    throw new WireError(path, `expected a boolean, got ${describe(value)}`);
  }
  return value;
}

export function boolOr(value: unknown, path: string, fallback: boolean): boolean {
  return value === undefined || value === null ? fallback : bool(value, path);
}

export function nullableBool(value: unknown, path: string): boolean | null {
  return value === undefined || value === null ? null : bool(value, path);
}

/** One of a fixed set. The api's own vocabulary, so a new value is a failure. */
export function oneOf<const T extends readonly string[]>(
  value: unknown,
  path: string,
  allowed: T,
): T[number] {
  const found = raw(value, path);
  if (!allowed.includes(found)) {
    throw new WireError(path, `expected one of ${allowed.join(', ')}, got ${found}`);
  }
  return found;
}

export function optOneOf<const T extends readonly string[]>(
  value: unknown,
  path: string,
  allowed: T,
): T[number] | undefined {
  if (value === undefined || value === null) return undefined;
  return oneOf(value, path, allowed);
}

/** A dollar price, a size or a rate: a decimal the server already rendered. */
export function dec(value: unknown, path: string): Dec {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  throw new WireError(path, `expected a decimal, got ${describe(value)}`);
}

// ---------------------------------------------------------------------------
// Rupees
// ---------------------------------------------------------------------------

/**
 * Integer paise, as the app's `Paise` string. See the decision at the top.
 *
 * A string is accepted as well as a number so that the day the api starts
 * sending paise as a string - the shape `docs/schema-requests/module-4.md`
 * section 3 originally asked for - nothing here changes.
 */
export function paise(value: unknown, path: string): Paise {
  if (typeof value === 'number') {
    if (!Number.isInteger(value)) {
      throw new WireError(path, `paise must be a whole number, got ${value}`);
    }
    if (!Number.isSafeInteger(value)) {
      throw new WireError(path, `paise ${value} is past where a JSON number stays exact`);
    }
    return String(value);
  }
  if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) {
    return value.trim();
  }
  throw new WireError(path, `expected integer paise, got ${describe(value)}`);
}

export function optPaise(value: unknown, path: string): Paise | undefined {
  return value === undefined || value === null ? undefined : paise(value, path);
}

export function paiseOrZero(value: unknown, path: string): Paise {
  return value === undefined || value === null ? '0' : paise(value, path);
}

// ---------------------------------------------------------------------------
// Shapes that recur
// ---------------------------------------------------------------------------

import type { NudgeCostPart } from '../contracts';

/**
 * A cost or impact line as parts, never a sentence the server formatted
 * (module-4.md section 3 note 3, section 8). A rupee inside one is still
 * integer paise, rendered by `<MoneyText/>`.
 */
export function costParts(value: unknown, path: string): NudgeCostPart[] {
  return arrOr(value, path).map((part, i) => {
    const where = `${path}[${i}]`;
    const record = obj(part, where);
    if ('paise' in record) return { paise: paise(record.paise, `${where}.paise`) };
    return { text: text(record.text, `${where}.text`) };
  });
}

/** Map an array, naming each element's path, so a failure says which row. */
export function list<T>(
  value: unknown,
  path: string,
  read: (element: WireObject, path: string) => T,
): T[] {
  return arrOr(value, path).map((element, i) =>
    read(obj(element, `${path}[${i}]`), `${path}[${i}]`),
  );
}
