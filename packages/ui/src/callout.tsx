import type { ReactNode } from 'react';

import { cn } from './cn';

export type CalloutTone = 'info' | 'warning';

const TONES: Record<CalloutTone, string> = {
  info: 'bg-info-bg border-info-line text-fg',
  // The words stay ink, for contrast; the clock and the border carry the amber.
  warning: 'bg-warn-bg border-warn-line text-fg [&_svg]:text-amber',
};

export interface CalloutProps {
  tone?: CalloutTone;
  /** Gap and market-shut warnings carry a clock, per the PRD. */
  icon?: 'clock' | 'none';
  children: ReactNode;
  className?: string;
}

function Clock() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      className="mt-0.5 shrink-0"
    >
      <circle cx="8" cy="8" r="6.25" />
      <path d="M8 4.5V8l2.5 1.5" strokeLinecap="round" />
    </svg>
  );
}

/** A tinted note. `role="note"`: informative, not an alert that interrupts. */
export function Callout({ tone = 'info', icon = 'none', children, className }: CalloutProps) {
  return (
    <div
      role="note"
      className={cn(
        'rounded-kisa flex gap-2 border px-4 py-3 text-[13px] leading-snug',
        TONES[tone],
        className,
      )}
    >
      {icon === 'clock' ? <Clock /> : null}
      <div>{children}</div>
    </div>
  );
}
