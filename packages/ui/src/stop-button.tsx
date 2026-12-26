import type { ButtonHTMLAttributes } from 'react';

import { cn } from './cn';

/**
 * STOP: always there, never shouting. A calm black pill with a red dot, as in
 * the design (docs/design/kisa/kisa.css `.stop-pill`). `bg-stop` is the token;
 * the dot is drawn by `before:` so the accessible name stays the label alone.
 */
const STYLE =
  'inline-flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-full bg-stop ' +
  'pl-3.5 pr-4 text-[13px] font-semibold tracking-[0.04em] text-white ' +
  'transition-[filter] hover:brightness-150 disabled:cursor-not-allowed disabled:opacity-60 ' +
  "before:size-2 before:shrink-0 before:rounded-full before:bg-risk before:content-[''] " +
  'before:shadow-[0_0_0_3px_rgba(229,83,61,0.25)]';

export interface StopLinkProps {
  /** Where STOP goes (S26). A real link, so it works before scripts load. */
  href: string;
  className?: string;
}

/**
 * STOP: the one stop control, on every signed-in screen, never behind a dialog.
 * It is a link in the header (a navigation to S26) and a button on S26 itself.
 */
export function StopLink({ href, className }: StopLinkProps) {
  return (
    <a href={href} aria-label="STOP: pause everything" className={cn(STYLE, className)}>
      STOP
    </a>
  );
}

export function StopButton({
  className,
  children = 'STOP',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      aria-label={
        typeof children === 'string' && children === 'STOP' ? 'STOP: pause everything' : undefined
      }
      className={cn(STYLE, className)}
      {...props}
    >
      {children}
    </button>
  );
}
