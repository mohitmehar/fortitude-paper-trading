import { MoneyText } from '@fortitude/ui';

/**
 * The rupee result of the trade an order closed, beside that order in the list.
 * It is the api's own `net_paise` for the closed trade (`GET /v1/trades/closed`,
 * matched on the order that closed it), so it is the same on every device.
 * An order the api has no result for shows nothing.
 */
export function CloseResult({ paise }: { paise: number | undefined }) {
  if (paise === undefined) return null;
  const zero = Math.abs(paise) < 50;
  return (
    <MoneyText
      paise={zero ? '0' : String(paise)}
      whole
      signed={!zero}
      tone={zero ? 'default' : paise < 0 ? 'down' : 'up'}
      className="whitespace-nowrap font-semibold"
    />
  );
}
