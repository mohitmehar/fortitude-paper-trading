/**
 * The design's buttons, cards and chips (`docs/design/kisa/kisa.css`) as class
 * strings, for the screens this track owns (onboarding and home). Tokens only:
 * every colour is a name from `app/globals.css`.
 */

export const BTN_GO =
  'bg-go hover:bg-accent-deep shadow-go inline-flex min-h-12 items-center justify-center gap-2 rounded-full px-6 text-[15px] font-semibold text-white transition active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none';

export const BTN_GO_LG = `${BTN_GO} min-h-14 px-7 text-base`;

export const BTN_GHOST =
  'border-line-faint bg-raised text-fg hover:bg-hover inline-flex min-h-12 items-center justify-center gap-2 rounded-full border px-6 text-[15px] font-semibold transition active:scale-[0.98] disabled:opacity-40';

export const BTN_SOFT =
  'bg-paper-2 text-fg hover:bg-hover inline-flex min-h-11 items-center justify-center gap-2 rounded-full px-4 text-sm font-semibold';

export const CARD = 'bg-raised border-line rounded-card shadow-card border p-5 sm:p-6';

export const CARD_LIFT = 'bg-raised border-line rounded-card shadow-lift border p-5 sm:p-6';

export const CHIP =
  'border-line-strong bg-raised text-fg hover:bg-hover inline-flex min-h-11 items-center gap-1.5 rounded-full border px-4 text-sm font-medium transition aria-checked:border-fg aria-checked:bg-fg aria-checked:text-white disabled:opacity-50';

export const LABEL = 'text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]';

export const BADGE_PLAIN =
  'bg-paper-2 text-fg-2 rounded-full px-2.5 py-0.5 text-[11px] font-semibold';
export const BADGE_WARN =
  'bg-warn-bg text-amber rounded-full px-2.5 py-0.5 text-[11px] font-semibold';
export const BADGE_SAFE =
  'bg-protected-bg text-up rounded-full px-2.5 py-0.5 text-[11px] font-semibold';

export const INPUT =
  'border-line-faint bg-raised text-fg focus:border-go focus:ring-info-bg min-h-12 w-full rounded-[16px] border-[1.5px] px-4 text-base outline-none focus:ring-4';

export const LINKISH = 'text-link hover:text-link-hover min-h-11 font-semibold';
