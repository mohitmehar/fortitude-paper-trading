import { Suspense, type ReactNode } from 'react';

import { AppShell } from '@/components/app-shell';
import { KisaProvider } from '@/components/kisa';
import { PausedBanner } from '@/components/paused-banner';
import { ShellBalance } from '@/components/shell-balance';
import { MoneyText } from '@fortitude/ui';
import { footerFigures, traderInitials, traderName, user } from '@/lib/fixtures';
import { fixturesOn } from '@/lib/server/origin';

/**
 * Every signed-in screen lives in this group, so none can ship without the
 * header and the STOP button in it, and every one has Kisa, the companion
 * (`useKisa()` works anywhere below).
 *
 * The paused banner and the balance each need a request, so they stream inside
 * a `<Suspense>` rather than being awaited: with `cacheComponents` on, a read
 * in the layout makes **every** signed-in route a blocking one.
 *
 * Against the real api none of the frame is invented: the balance is read from
 * the api (`ShellBalance`), and the identity and footer figures that used to
 * be a fixture are read in the browser from the api (`/v1/me`, the alerts), or absent. Under `FORTITUDE_FIXTURES=1` the old
 * fixture frame is what you get, by name.
 */
export default function SignedInLayout({ children }: { children: ReactNode }) {
  const fixtures = fixturesOn();
  return (
    <KisaProvider>
      <AppShell
        balance={
          <Suspense fallback={null}>
            <ShellBalance />
          </Suspense>
        }
        footerFigures={
          fixtures
            ? footerFigures.map((f) => (
                <span key={f.label} className="whitespace-nowrap">
                  {f.label}{' '}
                  {'paise' in f ? (
                    <MoneyText paise={f.paise} whole className="text-fg-2" />
                  ) : (
                    <span className="num text-fg-2">{f.count}</span>
                  )}
                </span>
              ))
            : undefined
        }
        identity={
          fixtures
            ? { label: `Signed in as ${traderName}`, initials: traderInitials }
            : { label: 'Signed in', initials: 'You' }
        }
        unreadAlerts={fixtures ? user.unreadAlerts : 0}
        live={!fixtures}
        banner={
          <Suspense fallback={null}>
            <PausedBanner />
          </Suspense>
        }
      >
        {children}
      </AppShell>
    </KisaProvider>
  );
}
