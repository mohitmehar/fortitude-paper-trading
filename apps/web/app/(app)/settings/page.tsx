import { ApiState } from '@/components/api-state';
import { ScreenTitle } from '@/components/screen-title';
import { SettingsView, type LimitsSummary } from '@/components/trust/settings-view';
import { getEquityPaise, getLimits, getSettingsScreen } from '@/lib/api/server';
import { clampRiskPaise, perTradeLimitPaise } from '@/lib/risk-default';
import { habitProfile } from '@/lib/fixtures/habit';
import { fixturesOn } from '@/lib/server/origin';
import { TRADES_COLUMNS, TRADES_MAX_ROWS } from '@/lib/export-columns';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Settings · Fortitude' };
/**
 * A blocking route: the whole screen is this read, so there is no useful shell
 * to prerender ahead of it. `cacheComponents` offers streaming, caching or
 * blocking; caching a figure a trader acts on is the one option that is never
 * right here.
 */
export const instant = false;

/**
 * S32 (Y3, Y4, C4, G5, G10, Z4) on the Kisa design (`docs/design/kisa/settings.html`):
 * one page with sections, which is what works on a phone.
 *
 * **Four calls, not one.** Module 4 assumed a single `GET /v1/settings`;
 * section 10 found that the api has `/v1/me/settings`, `/v1/me/access-log`,
 * `/v1/paper-account` and `/v1/export`, and that the screen was the thing to
 * change. `getSettingsScreen` makes the four in parallel.
 *
 * The habit-profile block is the one part with no read endpoint behind it -
 * only `POST /v1/habit-profile/clear` exists - so its counts come from a fixture
 * only under `FORTITUDE_FIXTURES=1`. On a real api the screen shows no counts
 * (it will not invent a habit) and offers the clear button, which is real. The
 * gap is filed in module-4.md section 11.
 */
export default async function SettingsPage() {
  let screen: Awaited<ReturnType<typeof getSettingsScreen>>;
  let limits: LimitsSummary | null = null;
  let nowPaise: string | null = null;
  try {
    const [settings, signed, equity] = await Promise.all([
      getSettingsScreen(),
      // The summary card only: a failed limits read loses the card, not the screen.
      getLimits().catch(() => null),
      getEquityPaise(),
    ]);
    screen = settings;
    // The api's default ignores a tightened limit: show the lower of the two.
    const tightest = perTradeLimitPaise(signed?.accountLimits);
    screen = {
      ...settings,
      paperAccount: {
        ...settings.paperAccount,
        defaultRiskPaise: clampRiskPaise(settings.paperAccount.defaultRiskPaise, tightest),
      },
    };
    nowPaise = equity;
    if (signed !== null) {
      const by = (id: string) => signed.accountLimits.find((l) => l.id === id);
      limits = {
        perTradePaise: by('per_trade')?.paise,
        dayPaise: by('day')?.paise,
        leverage: by('leverage')?.value,
        open: by('open')?.value,
        trades: by('trades')?.value,
      };
    }
  } catch (error) {
    unstable_rethrow(error);
    return (
      <>
        <ScreenTitle title="Settings" />
        <ApiState error={error} />
      </>
    );
  }

  return (
    <SettingsView
      me={screen.me}
      accessLog={screen.accessLog}
      paperAccount={screen.paperAccount}
      exportInfo={screen.export}
      habitProfile={fixturesOn() ? habitProfile() : null}
      exportColumns={TRADES_COLUMNS}
      exportMaxRows={TRADES_MAX_ROWS}
      limits={limits}
      nowPaise={nowPaise}
    />
  );
}
