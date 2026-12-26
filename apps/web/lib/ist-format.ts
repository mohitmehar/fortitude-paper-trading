/**
 * "19 Nov, 1:09 am" in IST (storage is UTC; display is Asia/Kolkata).
 *
 * Fixed zone, fixed locale, so the server's render and the browser's agree.
 * An unreadable time is an empty string: the caller leaves the label out.
 */
const DAY = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: 'numeric',
  month: 'short',
});

const TIME = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
});

export function istWhen(value: string | Date): string {
  const at = typeof value === 'string' ? new Date(value) : value;
  if (!Number.isFinite(at.getTime())) return '';
  return `${DAY.format(at)}, ${TIME.format(at)
    .replace(/\s?([ap]m)/i, ' $1')
    .toLowerCase()}`;
}

/** "1:09:05 am", for a timeline that cares about seconds. */
const TIME_SECONDS = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  hour: 'numeric',
  minute: '2-digit',
  second: '2-digit',
  hour12: true,
});

export function istClock(value: string | Date): string {
  const at = typeof value === 'string' ? new Date(value) : value;
  if (!Number.isFinite(at.getTime())) return '';
  return TIME_SECONDS.format(at)
    .replace(/\s?([ap]m)/i, ' $1')
    .toLowerCase();
}
