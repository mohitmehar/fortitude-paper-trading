'use client';

import { useSyncExternalStore } from 'react';

/**
 * The clock, for countdowns. Read through an external store so no render path
 * calls `Date.now()`: with `cacheComponents` a time read during prerender
 * fails the build. On the server, and for the first client render, it is
 * `null`, and a countdown simply shows nothing until the browser has a time.
 */
let current: number | null = null;
const listeners = new Set<() => void>();
let timer: ReturnType<typeof setInterval> | null = null;

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  if (timer === null) {
    current = Date.now();
    timer = setInterval(() => {
      current = Date.now();
      for (const l of listeners) l();
    }, 30_000);
    queueMicrotask(() => {
      for (const l of listeners) l();
    });
  }
  return () => {
    listeners.delete(onChange);
    if (listeners.size === 0 && timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };
}

export function useNow(): number | null {
  return useSyncExternalStore(
    subscribe,
    () => current,
    () => null,
  );
}
