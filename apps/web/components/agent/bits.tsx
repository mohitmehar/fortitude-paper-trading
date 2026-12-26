import type { ReactNode } from 'react';

/**
 * The design's small pieces (`kisa.css`: `.label`, `.badge`, `.chip`, `.card`),
 * once, for the agent and strategy screens. Presentational only.
 */

export const CARD = 'rounded-card border-line bg-raised shadow-card border p-5 sm:p-[22px]';
export const CARD_LIFT = 'rounded-card border-line bg-raised shadow-lift border p-5 sm:p-[22px]';

export function Label({ children, className = '' }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={`text-fg-3 font-sans text-xs font-semibold uppercase tracking-[0.06em] ${className}`}
    >
      {children}
    </span>
  );
}

const BADGE = {
  plain: 'bg-paper-2 text-fg-2',
  safe: 'bg-protected-bg text-up',
  warn: 'bg-warn-bg text-amber',
  risk: 'bg-risk-band text-risk',
  ink: 'bg-fg text-white',
  go: 'bg-kisa-soft text-kisa-deep',
} as const;

export function Badge({
  tone = 'plain',
  children,
}: {
  tone?: keyof typeof BADGE;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-[9px] py-[3px] text-[11px] font-semibold ${BADGE[tone]}`}
    >
      {children}
    </span>
  );
}

/** A small read-only chip, as on the design's event rows. */
export function Tag({ children }: { children: ReactNode }) {
  return (
    <span className="border-line-strong bg-raised text-fg-2 inline-flex items-center rounded-full border px-[9px] py-[3px] text-xs font-medium">
      {children}
    </span>
  );
}

/** A toggle chip: dark when on, with a tick, as the design's `.pick .chip`. */
export function ToggleChip({
  on,
  onToggle,
  children,
}: {
  on: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onToggle}
      className={`inline-flex min-h-11 items-center gap-1.5 rounded-full border px-[13px] text-[13px] font-medium ${
        on ? 'border-fg bg-fg text-white' : 'border-line-strong bg-raised text-fg-2 hover:text-fg'
      }`}
    >
      {on ? (
        <span aria-hidden="true" className="text-xs">
          ✓
        </span>
      ) : null}
      {children}
    </button>
  );
}

/** The design's segmented control, with tab semantics. */
export function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: readonly { id: T; label: ReactNode }[];
  onChange: (next: T) => void;
}) {
  return (
    <div
      role="tablist"
      aria-label={label}
      className="bg-paper-2 inline-flex gap-1 rounded-full p-1"
    >
      {options.map((option) => {
        const on = option.id === value;
        return (
          <button
            key={option.id}
            type="button"
            role="tab"
            aria-selected={on}
            onClick={() => onChange(option.id)}
            className={`min-h-11 rounded-full px-4 text-sm font-semibold ${
              on ? 'bg-raised text-fg shadow-soft' : 'text-fg-2 hover:text-fg'
            }`}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
