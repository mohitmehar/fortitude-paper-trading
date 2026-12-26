import { unstable_rethrow } from 'next/navigation';
import { connection } from 'next/server';

import { BalancePill, type BalanceFigures } from '@/components/balance-pill';
import { getShellAccount } from '@/lib/api/server';
import { ApiUnreachable } from '@/lib/api/transport';
import { account } from '@/lib/fixtures';
import { fixturesOn } from '@/lib/server/origin';

/**
 * "Free X of Y" in the top bar, as the design draws it (`Free ₹21,000 of
 * ₹25,000`, the free figure bold).
 *
 * One source: the paper wallet as the api states it (`GET /v1/account`) - free
 * is its `free_paise`, the total its `equity_paise`. Nothing is worked out
 * here. (It used to be built from `getAccountFigures`, which takes the 20%
 * spare of risk check 4 off the free figure and approximates equity from the
 * open positions, so the bar said ₹20,000 free while the api said ₹25,000.)
 *
 * `connection()` comes first, outside any `catch`: with `cacheComponents` the
 * build prerenders a static shell and interrupts request-bound reads by
 * throwing. A `catch` that swallowed that signal baked the failure state into
 * every page's shell, which is why most pages said "Balance not available"
 * while the api was up. The signal is also re-thrown from the `catch`, in case
 * the transport wrapped it.
 *
 * If the api cannot be read the bar shows no pill at all - never a placeholder
 * sentence, never the last number it had, never an invented one. The client
 * pill then reads `/api/v1/account` again as he moves between screens.
 */
export async function ShellBalance() {
  if (fixturesOn()) {
    return (
      <BalancePill initial={{ freePaise: account.freePaise, totalPaise: account.accountPaise }} />
    );
  }
  await connection();
  let initial: BalanceFigures | null;
  try {
    const view = await getShellAccount();
    initial = { freePaise: view.freePaise, totalPaise: view.equityPaise };
  } catch (error) {
    unstable_rethrow(error instanceof ApiUnreachable ? error.cause : error);
    unstable_rethrow(error);
    initial = null;
  }
  return <BalancePill initial={initial} live />;
}
