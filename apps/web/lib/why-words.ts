import { shortInstrumentName } from './instruments';
import { causeWords, nudgeWords, stepWords } from './order-words';

/**
 * "Why did this happen", in plain words.
 *
 * `build_trace` sends finished sentences with the engine's codes in them
 * (`filled (venue)`, `taker`, `late_night`, dollar prices). These pure functions
 * read those exact shapes and say them the way a trader would. A line that is
 * not in a known shape is passed through tidied, never guessed at, so an
 * unfamiliar record still shows what it says. Nothing here works out money: a
 * rupee figure is either a rounding of one the api already sent, or a price
 * turned into rupees by the caller at the api's own rate.
 */

const MONTHS = 'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec';

/** "19 Nov 01:51" (IST, 24 hour) -> "19 Nov, 1:51 am". */
export function friendlyTimes(text: string): string {
  return text.replace(
    new RegExp(`\\b(\\d{1,2}) (${MONTHS}) (\\d{1,2}):(\\d{2})\\b`, 'g'),
    (_all, day: string, month: string, hour: string, minute: string) => {
      const h = Number(hour);
      const suffix = h >= 12 ? 'pm' : 'am';
      return `${day} ${month}, ${h % 12 === 0 ? 12 : h % 12}:${minute} ${suffix}`;
    },
  );
}

/** Long decimals as the record stores them ("3846.110000000000000000") without the padding. */
export function tidy(line: string): string {
  return shortInstrumentName(line)
    .replace(/(\d+\.\d*?[1-9])0{3,}\b/g, '$1')
    .replace(/(\d+)\.0{3,}\b/g, '$1');
}

const GROUPED = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });

/**
 * Rupee amounts in a sentence, in whole rupees ("₹291.00" -> "₹291", "-₹2.06" -> "-₹2").
 * `up` rounds a "most you could lose" up, as the api does; otherwise to the nearest.
 * Works on the digits as text and bigint, never a float.
 */
export function wholeRupeesIn(text: string, up = false): string {
  return text.replace(
    /(-|−)?₹([\d,]+)(?:\.(\d{1,2}))?/g,
    (_m, sign: string | undefined, whole: string, frac: string | undefined) => {
      let rupees = BigInt(whole.replace(/,/g, ''));
      const paise = frac === undefined ? 0 : Number(frac.padEnd(2, '0'));
      if (paise > 0 && (up || paise >= 50)) rupees += 1n;
      if (rupees === 0n) return '₹0';
      // A true minus, joined to its number so it never wraps onto a line of its own.
      return `${sign === undefined ? '' : '−\u2060'}₹${GROUPED.format(rupees)}`;
    },
  );
}

export type Rate = { mark: string; markPaise: string } | null;

export type FillLine = {
  orderId: string;
  contracts: number;
  price: string;
  fee: string | null;
};

/** "FT-1119-0024: 30 at 3884.52, taker, fee ₹1.05" -> its parts. Null for any other shape. */
export function parseFill(line: string): FillLine | null {
  const m =
    /^(FT-[A-Z0-9-]+): (\d+) at ([\d.]+)(?:, [a-z]+)?(?:, fee (-?₹[\d,]+(?:\.\d{1,2})?))?\s*$/.exec(
      tidy(line.trim()),
    );
  if (m === null) return null;
  return { orderId: m[1], contracts: Number(m[2]), price: m[3], fee: m[4] ?? null };
}

export type OrderGroup = {
  orderId: string;
  role: string;
  /** Extra sentence after the head ("Filled 12 of 30 contracts."). */
  note: string | null;
  steps: { state: string; cause: string; at: string }[];
};

/**
 * "Orders and states" lines into one group per order, plus the lines that are
 * not an order or a step (the nudge, anything unfamiliar). Null when the first
 * line is not an order head, so an unknown record is shown as it is.
 */
export function parseOrderLines(
  lines: readonly string[],
): { groups: OrderGroup[]; rest: string[] } | null {
  const groups: OrderGroup[] = [];
  const rest: string[] = [];
  for (const raw of lines) {
    const head = /^(FT-[A-Z0-9-]+): ([a-z_]+),? ?([a-z_ ]*)\.?(?: (.*))?$/.exec(raw.trim());
    const step = /^\s+(.+?): ([a-z_]+) \((.+)\)$/.exec(raw);
    if (!raw.startsWith(' ') && head !== null) {
      groups.push({ orderId: head[1], role: head[2], note: head[4] ?? null, steps: [] });
    } else if (raw.startsWith(' ') && step !== null && groups.length > 0) {
      groups[groups.length - 1].steps.push({ at: step[1], state: step[2], cause: step[3] });
    } else {
      rest.push(raw.trim());
    }
  }
  if (groups.length === 0) return null;
  return { groups, rest };
}

/** The step's words, from the engine's state: unknown ones are humanised, never shown with underscores. */
export function stepLine(state: string, cause: string): string {
  const known = stepWords(state);
  const step = known === 'Updated' ? humanise(state) : known;
  const why = causeWords(cause);
  return why === null ? step : `${step} ${why}`;
}

function humanise(code: string): string {
  const words = code.replace(/_/g, ' ').trim();
  return words === '' ? 'Updated' : words.charAt(0).toUpperCase() + words.slice(1);
}

export function roleTitle(role: string): string {
  switch (role) {
    case 'entry':
      return 'Entry order';
    case 'stop':
    case 'protective_stop':
      return 'Stop order';
    case 'target':
      return 'Target order';
    case 'close':
      return 'Close order';
    default:
      return 'Order';
  }
}

/** "A nudge was shown: late_night." / "You were shown: ..." into a sentence with no code in it. */
export function nudgeLine(line: string): string | null {
  const m = /^A nudge was shown: ([a-z_]*)\.?$/.exec(line.trim());
  if (m === null) return null;
  const words = nudgeWords(m[1]);
  return words === null
    ? 'You were shown a note before you placed this.'
    : `You were shown ${words} before you placed this.`;
}

/**
 * "The card showed long Gold; the most you could lose was ₹291.00." into its parts:
 * the way the trade went (up or down), the name, and the loss text. Null for any other shape.
 */
export function parseCardLine(
  line: string,
): { direction: 'up' | 'down'; name: string; loss: string } | null {
  const m =
    /^The card showed (long|short) (.+?); the most you could lose was (-?₹[\d,]+(?:\.\d{1,2})?)\.?$/.exec(
      line.trim(),
    );
  if (m === null) return null;
  return {
    direction: m[1] === 'long' ? 'up' : 'down',
    name: shortInstrumentName(m[2]),
    loss: m[3],
  };
}

/**
 * The api writes each stop move into "Orders and states" as a sentence and also
 * sends it whole in `stop_moves[]`. The screen draws the structured one in
 * rupees, so the sentence is dropped from the list when the structured moves
 * are there (never when they are not, so an older api still shows its line).
 */
export function isStopMoveLine(line: string): boolean {
  return (
    /: Stop moved from .+ to .+: at risk /.test(line) || /: Stop move to .+ refused: /.test(line)
  );
}

/** Result lines in plain words, with whole rupees. */
export function resultLine(line: string): string {
  const t = line.trim();
  if (t === 'Open, protected') return 'Open, and your stop is in place.';
  if (t === 'Open, no stop in place yet') return 'Open, but no stop is in place yet.';
  const final = /^Final result: (.+)\.$/.exec(t);
  if (final !== null) return `Final result: ${wholeRupeesIn(final[1])}.`;
  const so = /^Result so far: (.+)\.$/.exec(t);
  if (so !== null) return `So far: ${wholeRupeesIn(so[1])}.`;
  return wholeRupeesIn(t);
}

/** True when the Result section says the trade is over. */
export function isClosedResult(lines: readonly string[]): boolean {
  return lines.some((l) => /^(Final result|Closed)/.test(l.trim()));
}

/** Check names, by number: the engine's own numbering, in the design's words. */
export const CHECK_NAMES: Record<number, string> = {
  0: 'Safety gate: prices live, trading not paused',
  1: 'Market open, not resting',
  2: 'Loss at the stop fits one trade',
  3: 'Leverage at or under 5x, forced close far enough',
  4: 'Enough free money, a fifth spare',
  5: 'Price close to the live price',
  6: 'Not a repeat',
  7: 'Today’s losses still fit',
  8: 'Room for open trades and today’s count',
};

/** "Resume a strategy to trade again" and the like, in a check's own sentence. */
export function checkNote(note: string): string {
  return tidy(note).replace(
    /Everything is stopped\. Resume a strategy to trade again\.?/i,
    'Trading is paused. Resume on the STOP page.',
  );
}
