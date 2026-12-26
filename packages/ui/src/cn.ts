/**
 * The shadcn/ui class merger.
 *
 * `clsx` resolves the conditionals; `tailwind-merge` then drops earlier Tailwind
 * classes that a later one overrides, so a caller's `className` always wins over
 * a component's default rather than depending on stylesheet order.
 */

import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
