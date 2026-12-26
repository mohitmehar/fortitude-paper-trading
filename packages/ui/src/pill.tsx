import type { ReactNode } from 'react';

import { cn } from './cn';

export type PillTone = 'neutral' | 'protected' | 'warning' | 'danger' | 'info';

/** The design's `.badge`: a soft tint and its own colour, no border. */
const TONES: Record<PillTone, string> = {
  neutral: 'bg-hover text-fg-2',
  protected: 'bg-protected-bg text-up',
  warning: 'bg-warn-bg text-amber',
  danger: 'bg-risk-band text-down',
  info: 'bg-info-bg text-link',
};

export interface PillProps {
  tone?: PillTone;
  children: ReactNode;
  className?: string;
}

/** A small status label. Always carries words, never colour alone. */
export function Pill({ tone = 'neutral', children, className }: PillProps) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold',
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
