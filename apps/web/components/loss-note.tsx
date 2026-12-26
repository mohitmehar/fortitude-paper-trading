import type { ReactNode } from 'react';

import { MoneyText } from '@fortitude/ui';

import type { PreviewResponse } from '../lib/contracts';

/**
 * The line under "most you can lose": what is inside it, in rupees, as the
 * design has it ("₹18 fees with GST + ₹11 for a day's funding"). Both figures
 * are the server's (`feesWithGstPaise`, `fundingPerDayPaise`); nothing is
 * added or taken away here. Without the fee figure it falls back to the words.
 */
export function lossNote(
  preview: Pick<PreviewResponse, 'feesWithGstPaise' | 'fundingPerDayPaise'>,
  explain: (text: string) => ReactNode = (text) => text,
): ReactNode {
  if (preview.feesWithGstPaise === undefined) return explain("after fees and a day's funding");
  const pays = preview.fundingPerDayPaise.trim().startsWith('-');
  // Under a rupee reads as words, as the cost-to-hold tile says it, never "₹0".
  const underARupee = /^-?\d{1,2}$/.test(preview.fundingPerDayPaise.trim());
  if (!pays && underARupee) {
    return (
      <>
        includes <MoneyText paise={preview.feesWithGstPaise} whole round="up" /> fees with GST and
        under ₹1 for a day&rsquo;s {explain('funding')}
      </>
    );
  }
  return (
    <>
      includes <MoneyText paise={preview.feesWithGstPaise} whole round="up" /> fees with GST
      {pays ? (
        <> and a day of {explain('funding')}, which pays you</>
      ) : (
        <>
          {' '}
          + <MoneyText paise={preview.fundingPerDayPaise} whole round="up" /> for a day&rsquo;s{' '}
          {explain('funding')}
        </>
      )}
    </>
  );
}
