import type { ReactNode } from 'react';

import { cn } from './cn';

export interface LabelledRowProps {
  /** Usually words; a node when a term in it is explained on tap. */
  label: ReactNode;
  children: ReactNode;
  /** Mono for numbers, prices and IDs in a column. */
  mono?: boolean;
  className?: string;
}

/**
 * One key/value row with a 120px key column. Render inside a `<dl>`; the
 * wrapping `<div>` is the markup HTML permits for grouping a dt/dd pair.
 */
export function LabelledRow({ label, children, mono = false, className }: LabelledRowProps) {
  return (
    <div
      className={cn(
        'border-line grid grid-cols-[120px_1fr] items-baseline gap-3 border-t py-2.5 first:border-t-0',
        className,
      )}
    >
      <dt className="text-fg-3 text-[13px] font-medium">{label}</dt>
      <dd className={cn('text-fg m-0 min-w-0 text-[15px]', mono && 'num')}>{children}</dd>
    </div>
  );
}
