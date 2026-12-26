/**
 * Shared React components.
 *
 * Two kinds live here. shadcn/ui primitives, copied in so they are ours to
 * change, and the Fortitude pieces that must look and behave the same on every
 * screen:
 *
 * - `StopButton`/`StopLink`  STOP, on every signed-in screen, no dialog
 * - `MoneyText`      the only way a rupee figure is rendered (integer paise)
 * - `AmberValue`     an AI-filled value, with the one tap that confirms it
 * - `TradeCard`      the shell every way of trading produces (S13)
 * - `MarginModeToggle` isolated or cross, per trade, worded by the server
 * - `Nudge`          an AI nudge against a costly habit (T12); always soft
 * - `KisaFace`       the companion's clover face, one drawing everywhere
 * - `SlideToConfirm` the approval control; a real button, disabled until ready
 * - `Pill`, `Callout`, `LabelledRow`  the small parts of a card
 *
 * User-facing strings here must never name the venue (CLAUDE.md rule 9);
 * `apps/web/tests/no-venue-name.test.ts` fails the build if one does.
 *
 * This package is exempt from the platform-neutrality check in
 * `packages/core-ts`: shared React components are React by definition.
 */

export { cn } from './cn';
export { Button, buttonVariants, type ButtonProps } from './button';
export { AmberValue, type AmberValueProps } from './amber-value';
export { Callout, type CalloutProps, type CalloutTone } from './callout';
export {
  LeverageLadder,
  type LadderOdds,
  type LadderRow,
  type LeverageLadderProps,
} from './leverage-ladder';
export {
  availableMarginPaise,
  coverPaise,
  GOOD_DAY_HUNDREDTHS,
  hundredthsToText,
  ladderFigures,
  ODDS_WINDOW_DAYS,
  type LadderFigures,
} from './leverage-ladder-math';
export { LabelledRow, type LabelledRowProps } from './labelled-row';
export {
  describeCostToHold,
  formatRupees,
  toPaise,
  type FormatRupeesOptions,
  type PaiseInput,
  type Rounding,
} from './money';
export { MoneyText, type MoneyTextProps } from './money-text';
export {
  MarginModeToggle,
  type MarginMode,
  type MarginModeChoice,
  type MarginModeToggleProps,
} from './margin-mode-toggle';
export { KisaFace, type KisaFaceProps, type KisaMood } from './kisa-face';
export { Nudge, type NudgeAction, type NudgeProps } from './nudge';
export { Pill, type PillProps, type PillTone } from './pill';
export { SlideToConfirm, type SlideToConfirmProps } from './slide-to-confirm';
export { StopButton, StopLink, type StopLinkProps } from './stop-button';
export { TradeCard, type TradeCardData, type TradeCardProps } from './trade-card';
