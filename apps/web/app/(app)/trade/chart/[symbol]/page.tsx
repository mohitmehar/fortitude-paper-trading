import { notFound, redirect } from 'next/navigation';

import { ChartTrading } from '@/components/chart/chart-trading';
import { findInstrument, instrumentAlias } from '@/lib/instruments';

export const metadata = { title: 'Chart · Fortitude' };

/**
 * The signed-in shell reads the path to mark the current nav item, which only
 * exists at request time. On a static route that resolves during prerender; on
 * this one, with a symbol in the path, it does not, so the route blocks rather
 * than prerendering a shell it would immediately replace.
 */
export const instant = false;

/**
 * S12, chart trading, on the Kisa design (`docs/design/kisa/chart.html`).
 * Desktop is the chart with a side card; a phone is the chart with the card as
 * a bottom sheet. The heading is drawn by `ChartTrading`, beside the live price.
 *
 * The stale, paused and shut-market states are the server's own: the chart
 * shows what the price age and market state in its answer say, and there is no
 * URL handle for faking one.
 */
export default async function ChartPage({ params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  const spec = findInstrument(symbol);
  if (spec === undefined) {
    // The plain names a trader types (oil, nasdaq, tesla) lead to the chart.
    const alias = instrumentAlias(symbol);
    if (alias !== undefined) redirect(`/trade/chart/${alias}`);
    notFound();
  }

  return <ChartTrading spec={spec} />;
}
