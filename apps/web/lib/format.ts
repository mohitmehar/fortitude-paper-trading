/**
 * A 24-hour move held as integer basis points (85 = 0.85%), shown as "+0.85%".
 * Integer maths only, so a percentage never passes through a float.
 */
export function formatBps(bps: number): string {
  const sign = bps < 0 ? '-' : '+';
  const magnitude = Math.abs(Math.trunc(bps));
  const whole = Math.floor(magnitude / 100);
  const frac = String(magnitude % 100).padStart(2, '0');
  return `${sign}${whole}.${frac}%`;
}
