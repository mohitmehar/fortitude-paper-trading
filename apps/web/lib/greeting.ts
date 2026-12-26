/** The greeting on home, by the hour in India (times are shown in Asia/Kolkata). */

/** Asia/Kolkata hour of the day, read on the device after it mounts. */
export function istHour(now: Date): number {
  const text = new Intl.DateTimeFormat('en-GB', {
    hour: 'numeric',
    hourCycle: 'h23',
    timeZone: 'Asia/Kolkata',
  }).format(now);
  return Number.parseInt(text, 10);
}

/**
 * Morning from 04:00, afternoon from noon, evening from 17:00, and a plain
 * "Hello" in the small hours (21:00 to 03:59), so a trader up at 04:30 is never
 * told "Good evening" and one at 01:00 is not told "Good morning".
 */
export function greetingFor(hour: number): string {
  if (hour >= 4 && hour < 12) return 'Good morning';
  if (hour >= 12 && hour < 17) return 'Good afternoon';
  if (hour >= 17 && hour < 21) return 'Good evening';
  return 'Hello';
}
