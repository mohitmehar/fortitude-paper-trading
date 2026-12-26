'use client';

import { useEffect, useState } from 'react';

/**
 * A live "4h 14m 09s" to a time the server sent (UTC ISO). The clock is read
 * in an effect, never during render, so a prerender cannot fail on it; until
 * the browser has a time it draws nothing.
 *
 * `short` drops the seconds: "in 3h 14m".
 */
export function Countdown({
  at,
  short = false,
  done = 'Now',
  className,
}: {
  at: string;
  short?: boolean;
  done?: string;
  className?: string;
}) {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    const first = window.setTimeout(tick, 0);
    const timer = window.setInterval(tick, 1000);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, []);
  const target = Date.parse(at);
  if (now === null || Number.isNaN(target)) return null;
  const left = Math.max(0, Math.floor((target - now) / 1000));
  return <span className={className}>{left === 0 ? done : spell(left, short)}</span>;
}

const pad = (n: number) => String(n).padStart(2, '0');

function spell(seconds: number, short: boolean): string {
  const days = Math.floor(seconds / 86_400);
  const hours = Math.floor((seconds % 86_400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (short) return `in ${hours}h ${pad(minutes)}m`;
  return `${hours}h ${pad(minutes)}m ${pad(seconds % 60)}s`;
}
