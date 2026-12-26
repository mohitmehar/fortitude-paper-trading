import { getTradingStatus } from '@/lib/api/server';
import { unstable_rethrow } from 'next/navigation';

/**
 * The admin's global kill switch, on every signed-in screen (Z1).
 *
 * Its own server component so it can **stream**. It is the only thing in the
 * shell that needs a request, and with `cacheComponents` on, a read in the
 * layout would make every signed-in route a blocking one - the home screen
 * would wait on a banner that is almost always absent. Inside a `<Suspense>`
 * the shell prerenders and this arrives when it arrives.
 *
 * A shell that cannot read the status shows **no banner** rather than a wrong
 * one. The engine refuses the entries either way: the banner is information,
 * not the control, so being briefly late or quietly absent is safe in a way
 * that claiming a wrong state is not.
 *
 * The wording is the api's own (`copy.TRADING_PAUSED_BANNER` and
 * `copy.TRADING_PAUSED`, which `fortitude_api.copy` has a scan over), rendered
 * as sent.
 */
export async function PausedBanner() {
  let banner: string | null = null;
  let message: string | null = null;
  try {
    const status = await getTradingStatus();
    if (!status.paused) return null;
    banner = status.banner;
    message = status.message;
  } catch (error) {
    unstable_rethrow(error);
    return null;
  }

  return (
    <p
      role="alert"
      className="border-down/45 bg-risk-band text-fg border-b px-4 py-2 text-center text-[13px]"
    >
      <span className="font-medium">{banner ?? 'Trading is paused by Fortitude'}</span> ·{' '}
      {message ?? 'Paused while we check something. Your stops are still in place.'}
    </p>
  );
}
