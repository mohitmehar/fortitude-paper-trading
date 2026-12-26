import type { LeverageVariant } from './contracts';

/**
 * Which leverage option renders. Q5 is unresolved, so the default is the
 * fallback: a plain list of levels with margin and buffer, and no odds line.
 */
export function readVariant(value: string | null | undefined): LeverageVariant {
  return value === 'A' || value === 'B' || value === 'C' || value === 'D' ? value : 'fallback';
}
