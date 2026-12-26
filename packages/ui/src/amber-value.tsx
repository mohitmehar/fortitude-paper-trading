'use client';

import type { ReactNode } from 'react';

import { cn } from './cn';

export interface AmberValueProps {
  /** Which field this is, for the screen reader: "Why", "Stop". */
  label: string;
  children: ReactNode;
  confirmed: boolean;
  onConfirm: () => void;
  className?: string;
}

/**
 * A value the AI filled in (CLAUDE.md rule 4). Amber until the trader taps it;
 * only then does it read as ordinary text. The slide to approve stays disabled
 * while any of these is unconfirmed, which `TradeCard` enforces.
 */
export function AmberValue({ label, children, confirmed, onConfirm, className }: AmberValueProps) {
  if (confirmed) {
    return <span className={className}>{children}</span>;
  }
  return (
    <span className={cn('inline-flex flex-col items-start gap-0.5', className)}>
      <button
        type="button"
        onClick={onConfirm}
        aria-label={`Confirm ${label}: ${typeof children === 'string' ? children : 'AI-filled value'}`}
        className="rounded-control border-amber-bright bg-warn-bg text-fg min-h-11 border-[1.5px] border-dashed px-3 py-1.5 text-left font-medium"
      >
        {children}
      </button>
      <span className="text-amber text-xs font-semibold">Tap to confirm</span>
    </span>
  );
}
