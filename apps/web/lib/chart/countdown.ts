/**
 * "in 2h 10m" until a scheduled time the server sent (ISO), or null when it
 * is missing, unreadable or already past. Whole minutes, rounded down, so it
 * never says an event is further off than it is.
 */
export function countdown(startsAt: string | undefined, now: number | null): string | null {
  if (startsAt === undefined || now === null) return null;
  const at = Date.parse(startsAt);
  if (Number.isNaN(at) || at <= now) return null;
  const minutes = Math.floor((at - now) / 60_000);
  if (minutes < 1) return 'in under a minute';
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = minutes % 60;
  if (days > 0) return `in ${days}d ${hours}h`;
  if (hours > 0) return `in ${hours}h ${mins}m`;
  return `in ${mins}m`;
}
