/**
 * The selector for an element marked `data-tour="<name>"`.
 *
 * Its own module, with no `'use client'`, so a server page can call it while
 * writing a `<ScreenTour/>`'s steps: a function exported from a client module
 * reaches a server component as a reference it cannot call.
 */
export function tourTarget(name: string): string {
  return `[data-tour="${name}"]`;
}
