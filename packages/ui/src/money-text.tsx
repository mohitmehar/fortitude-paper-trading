import { cn } from './cn';
import { formatRupees, type FormatRupeesOptions, type PaiseInput } from './money';

export interface MoneyTextProps extends FormatRupeesOptions {
  /** Integer paise. A float is refused and renders as an em dash. */
  paise: PaiseInput;
  tone?: 'default' | 'up' | 'down';
  /**
   * The design's big figures (`.money.xl/.lg/.md`): display face, bold, tight.
   * Leave unset for a figure inside a sentence or a column.
   */
  size?: 'xl' | 'lg' | 'md';
  className?: string;
}

const TONES = { default: '', up: 'text-up', down: 'text-down' } as const;

const SIZES = {
  xl: 'money text-[44px] leading-none sm:text-[56px]',
  lg: 'money text-[36px] leading-[1.05]',
  md: 'money text-2xl',
} as const;

/** The only way a rupee figure is rendered. Tabular digits, so columns line up. */
export function MoneyText({ paise, tone = 'default', size, className, ...format }: MoneyTextProps) {
  return (
    <span
      className={cn('num whitespace-nowrap', size ? SIZES[size] : null, TONES[tone], className)}
    >
      {formatRupees(paise, format)}
    </span>
  );
}
