import { ApiState } from '@/components/api-state';
import { ScreenTitle } from '@/components/screen-title';
import { LimitsView } from '@/components/trust/limits-view';
import { getLimits, getPositionsWithRisk, getWeekCalendar } from '@/lib/api/server';
import { limitMeters, type OpenRiskInput } from '@/lib/server/limits-meters';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Limits · Fortitude' };
/**
 * A blocking route: the whole screen is this read, so there is no useful shell
 * to prerender ahead of it. `cacheComponents` offers streaming, caching or
 * blocking; caching a figure a trader acts on is the one option that is never
 * right here.
 */
export const instant = false;

/**
 * S27 (K1-K4), from `GET /v1/limits`, on the Kisa design
 * (`docs/design/kisa/limits.html`). The US session for the market-hours card
 * comes from the curated calendar; if that cannot be read the card states the
 * rule without the clock. "Open risk now" comes from `GET /v1/positions` (the
 * engine's own "if every stop hit" total); if that read fails the card is left
 * out rather than shown as zero.
 *
 * Reachable from a `limit_or_guard_hit` push, so nothing here approves, signs
 * or widens anything (rule 15). The one write on the page tightens a limit,
 * behind two deliberate taps, and the server refuses anything looser.
 */
export default async function LimitsPage() {
  let view: Awaited<ReturnType<typeof getLimits>>;
  try {
    view = await getLimits();
  } catch (error) {
    unstable_rethrow(error);
    return (
      <>
        <ScreenTitle title="Limits" />
        <ApiState error={error} />
      </>
    );
  }
  const [calendar, open] = await Promise.all([
    getWeekCalendar(new Date()),
    getPositionsWithRisk()
      .then((r): OpenRiskInput => ({
        atRiskPaise: r.risk.atRiskIfAllStopsHitPaise,
        lossesAtStopPaise: r.positions.map((p) => p.lossAtStopPaise),
      }))
      .catch((error: unknown) => {
        unstable_rethrow(error);
        return null;
      }),
  ]);
  return (
    <LimitsView
      data={view}
      meters={limitMeters(view, open)}
      usMarket={calendar?.usMarket ?? null}
    />
  );
}
