import { shortInstrumentName } from './instruments';

/**
 * Alert sentences in plain words.
 *
 * The api words an alert from the trade's own terms ("Gold long filled",
 * "Silver (tracks the SLV silver fund) short filled"). A trader says "up" and
 * "down", "buy" and "sell", and the name of the market without its fund note.
 * These read the exact shapes the api sends and leave any other sentence as it
 * is, apart from the fund note and the words long and short.
 */

function stripFund(text: string): string {
  return shortInstrumentName(text);
}

/** "Gold long filled" -> "Your Gold buy was filled". Anything else: names and directions in plain words. */
export function plainAlertTitle(title: string): string {
  const t = stripFund(title).trim();
  const filled = /^(.+?) (long|short) filled\.?$/i.exec(t);
  if (filled !== null) {
    return `Your ${filled[1]} ${filled[2].toLowerCase() === 'long' ? 'buy' : 'sell'} was filled`;
  }
  return plainDirections(t);
}

/** Body: the same clean-up of names and directions. */
export function plainAlertBody(body: string): string {
  return plainDirections(stripFund(body)).trim();
}

function plainDirections(text: string): string {
  return text.replace(/\b(long|short)\b/gi, (w) => (w.toLowerCase() === 'long' ? 'up' : 'down'));
}

/** "2 alerts" / "1 alerts held ..." -> the right plural, and a full stop at the end. */
export function plainHeldNote(note: string): string {
  const fixed = note.replace(/\b1 alerts\b/, '1 alert').replace(/\b1 were\b/, '1 was');
  return /[.!?]$/.test(fixed.trim()) ? fixed.trim() : `${fixed.trim()}.`;
}
