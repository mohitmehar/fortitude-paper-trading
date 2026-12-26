'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { StopLink, cn } from '@fortitude/ui';

import { CommandBar, openCommandBar } from '@/components/command-bar';
import { KisaFace } from '@/components/kisa/face';
import { PlaceIcon } from '@/components/nav/place-icon';
import {
  StoppedBanner,
  initialOf,
  setupLeftHalfway,
  useShellMe,
  useUnreadAlerts,
  useWatchMoneyWrites,
} from '@/components/shell-live';
import { endSessionAndLeave } from '@/lib/api/sign-out';

/**
 * The signed-in frame, as the design's one top bar (docs/design/kisa/kisa.js
 * `nav()`): the brand, five places to go, the free balance, search, alerts
 * behind a bell, everything about "you" behind one menu, and STOP on every
 * screen (CLAUDE.md). On phones (760px, 47.5rem, and below) the five places become a
 * tab bar fixed to the bottom of the screen, and the page leaves room for it.
 *
 * The tab bar is the same `<nav>` as the desktop row, inside the header, so
 * it is part of the banner wherever it is drawn. That is why the bar's
 * frosted background is a sibling layer and not the header itself: a
 * backdrop filter on an ancestor would pin the "fixed" tab bar to the header.
 */

const PLACES = [
  { href: '/home', label: 'Home', icon: 'home', match: ['/home'] },
  { href: '/trade/ticket', label: 'Trade', icon: 'trade', match: ['/trade'] },
  { href: '/positions', label: 'Positions', icon: 'positions', match: ['/positions', '/orders'] },
  {
    href: '/automate',
    label: 'Automate',
    icon: 'automate',
    match: ['/automate', '/rules', '/strategies', '/agent'],
  },
  { href: '/news', label: 'News', icon: 'news', match: ['/news'] },
] as const;

const YOU = [
  { href: '/limits', label: 'Your limits' },
  { href: '/orders', label: 'Why did this happen' },
  { href: '/settings', label: 'Settings' },
  { href: '/feedback', label: 'Send feedback' },
] as const;

/** Only for staff: an ordinary trader is never offered a screen that refuses him. */
const ADMIN = { href: '/admin', label: 'Admin (staff only)' } as const;

/**
 * Where the Feedback link goes: the form, told which screen he came from
 * (`?from=`, a path inside the app; /feedback ignores anything else). From the
 * feedback page itself it stays plain, so the form never names itself.
 */
export function feedbackHref(pathname: string): string {
  if (
    pathname === '/feedback' ||
    pathname.startsWith('//') ||
    !/^\/[A-Za-z0-9/_\-.]{0,199}$/.test(pathname)
  )
    return '/feedback';
  return `/feedback?from=${pathname}`;
}

/**
 * The sticky top's height, published as `--shell-top` so a page's own sticky
 * row (components/nav/section-tabs.tsx) sits just under it, banners and all.
 */
function useShellTop() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const set = () =>
      document.documentElement.style.setProperty('--shell-top', `${el.offsetHeight}px`);
    set();
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return ref;
}

export function isActive(pathname: string, match: readonly string[]): boolean {
  return match.some((m) => pathname === m || pathname.startsWith(`${m}/`));
}

export interface AppShellProps {
  /** "Free X of Y". A slot, because it is read from the api and may stream. */
  balance: ReactNode;
  /** The figures at the left of the footer, if there are any to show. */
  footerFigures?: ReactNode;
  /**
   * Who is signed in, as the screen names them. Used as given in the stand-in
   * build; against the real api the frame reads `/v1/me` itself.
   */
  identity: { label: string; initials: string };
  /** The stand-in build's count. Against the real api the frame reads it. */
  unreadAlerts: number;
  /** Read who he is, his alerts and his pause state from the api. False: stand-in. */
  live?: boolean;
  /**
   * The paused banner (Z1), passed in rather than fetched here.
   *
   * This is a client component, and the banner is a server component inside
   * a `<Suspense>` so that it can stream: see `components/paused-banner.tsx`
   * and the note in the signed-in layout. The admin kill switch puts it on
   * every signed-in screen, and the engine refuses new entries either way.
   */
  banner?: ReactNode;
  children: ReactNode;
}

function Bell({ unread, active }: { unread: number; active: boolean }) {
  return (
    <Link
      href="/alerts"
      aria-label={unread > 0 ? `Alerts, ${unread} unread` : 'Alerts'}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'border-line-strong bg-raised relative inline-flex size-11 shrink-0 items-center justify-center rounded-full border',
        active ? 'text-fg shadow-soft' : 'text-fg-2 hover:text-fg',
      )}
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        width="17"
        height="17"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
      >
        <path d="M6 8a6 6 0 1 1 12 0c0 7 3 8 3 8H3s3-1 3-8" />
        <path d="M10 20a2 2 0 0 0 4 0" />
      </svg>
      {unread > 0 ? (
        <span
          aria-hidden="true"
          className="bg-down absolute -right-1 -top-1 min-w-[17px] rounded-full px-1 text-center text-[10px] font-bold leading-[17px] text-white"
        >
          {unread > 9 ? '9+' : unread}
        </span>
      ) : null}
    </Link>
  );
}

function YouMenu({
  identity,
  showAdmin,
}: {
  identity: AppShellProps['identity'];
  showAdmin: boolean;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  const pathname = usePathname();
  const [leaving, setLeaving] = useState(false);
  const [leaveError, setLeaveError] = useState<string | null>(null);

  // Close on navigation, on Escape, and on a click anywhere else.
  useEffect(() => {
    if (menu.current) menu.current.open = false;
  }, [pathname]);
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      if (menu.current?.open && !menu.current.contains(e.target as Node)) menu.current.open = false;
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && menu.current?.open) {
        menu.current.open = false;
        menu.current.querySelector('summary')?.focus();
      }
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, []);

  return (
    <details ref={menu} className="relative shrink-0">
      <summary
        aria-label={`You: ${identity.label}`}
        className="bg-fg flex size-11 cursor-pointer list-none items-center justify-center rounded-full text-[13px] font-semibold text-white [&::-webkit-details-marker]:hidden"
      >
        <span aria-hidden="true">{identity.initials}</span>
      </summary>
      <div className="border-line-strong bg-raised shadow-lift absolute right-0 top-[52px] z-40 min-w-[220px] rounded-2xl border p-1.5">
        <p className="text-fg-3 break-all px-3 pb-1 pt-2 text-xs">{identity.label}</p>
        <ul>
          {/* Small phones have no room for the search button in the bar. */}
          <li className="min-[25rem]:hidden">
            <button
              type="button"
              onClick={() => {
                if (menu.current) menu.current.open = false;
                openCommandBar();
              }}
              className="text-fg hover:bg-hover flex min-h-11 w-full items-center rounded-[10px] px-3 text-left text-sm"
            >
              Search
            </button>
          </li>
          {[...YOU, ...(showAdmin ? [ADMIN] : [])].map((item) => (
            <li key={item.label}>
              <Link
                href={item.href === '/feedback' ? feedbackHref(pathname) : item.href}
                className="text-fg hover:bg-hover flex min-h-11 items-center rounded-[10px] px-3 text-sm"
              >
                {item.label}
              </Link>
            </li>
          ))}
          <li className="border-line-faint mt-1 border-t pt-1">
            <button
              type="button"
              disabled={leaving}
              onClick={() => {
                setLeaving(true);
                setLeaveError(null);
                void endSessionAndLeave().then((outcome) => {
                  if (!outcome.ok) {
                    setLeaving(false);
                    setLeaveError(outcome.message);
                  }
                });
              }}
              className="text-fg hover:bg-hover flex min-h-11 w-full items-center rounded-[10px] px-3 text-left text-sm disabled:opacity-60"
            >
              {leaving ? 'Signing out…' : 'Sign out'}
            </button>
            {leaveError ? (
              <p role="alert" className="text-down px-3 pb-2 text-xs">
                {leaveError}
              </p>
            ) : null}
          </li>
        </ul>
      </div>
    </details>
  );
}

export function AppShell({
  balance,
  footerFigures,
  identity,
  unreadAlerts,
  live = false,
  banner,
  children,
}: AppShellProps) {
  const pathname = usePathname();
  const topRef = useShellTop();
  useWatchMoneyWrites();
  const me = useShellMe(live);
  const router = useRouter();
  const unfinished = live && setupLeftHalfway(me);
  // He left sign-up halfway: no screen here can work without his paper
  // account, so send him back to the step he left rather than show a dead form.
  useEffect(() => {
    if (unfinished) router.replace('/access');
  }, [unfinished, router]);
  const unread = useUnreadAlerts(live);
  // Against the api the initial and the menu come from who is signed in; the
  // stand-in build keeps its fixture frame (and its Admin entry).
  const shownIdentity = live
    ? {
        label: me.email ? `Signed in as ${me.email}` : 'Signed in',
        initials: initialOf(me.firstName) ?? initialOf(me.email) ?? 'You',
      }
    : identity;
  const showAdmin = live ? me.role === 'admin' : true;

  return (
    <div className="flex min-h-dvh flex-col">
      <div ref={topRef} className="sticky top-0 z-30">
        {banner}
        <StoppedBanner enabled={live} />
        <header className="relative isolate">
          <div
            aria-hidden="true"
            className="bg-bg/85 absolute inset-0 -z-10 backdrop-blur-[14px] backdrop-saturate-[1.4]"
          />
          <div
            className={cn(
              'min-[47.5625rem]:gap-3 min-[47.5625rem]:px-6 max-[29.9375rem]:gap-1 max-[29.9375rem]:px-3 mx-auto flex items-center gap-2 px-4 py-2.5',
              'max-w-[1180px]',
            )}
          >
            <Link
              href="/home"
              className="font-display text-fg max-[29.9375rem]:gap-1.5 max-[29.9375rem]:text-base flex min-h-11 min-w-0 shrink-0 items-center gap-2 text-lg font-bold tracking-tight"
            >
              <KisaFace size={28} />
              {/* The clover, the name and the green Paper tag stay at every width; on a small phone the tag is a size smaller. */}
              <span>Fortitude</span>
              <span className="bg-kisa-soft text-kisa-deep max-[29.9375rem]:px-1.5 max-[29.9375rem]:text-[10px] rounded-full px-2 py-0.5 font-sans text-[11px] font-semibold tracking-normal">
                Paper
              </span>
            </Link>

            <nav
              aria-label="Main"
              // On phones Kisa's orb sits inside this bar's row, at the right
              // (components/kisa/placement.ts, TAB_BAR_ORB_SLOT = the 60px of right
              // padding below), so she never floats over the page; five tabs share the rest.
              data-kisa-dock=""
              className={cn(
                'min-[47.5625rem]:ml-3',
                // Phones: a tab bar along the bottom of the screen.
                'max-[47.5rem]:bg-bg/95 max-[47.5rem]:border-line-strong max-[47.5rem]:fixed max-[47.5rem]:inset-x-0 max-[47.5rem]:bottom-0 max-[47.5rem]:z-30 max-[47.5rem]:border-t max-[47.5rem]:pl-1 max-[47.5rem]:pr-[60px] max-[47.5rem]:pb-[calc(6px+env(safe-area-inset-bottom))] max-[47.5rem]:pt-1.5 max-[47.5rem]:backdrop-blur-[14px]',
              )}
            >
              <ul className="max-[47.5rem]:gap-0 flex gap-1">
                {PLACES.map((item) => {
                  const active = isActive(pathname, item.match);
                  return (
                    <li key={item.href} className="max-[47.5rem]:min-w-0 max-[47.5rem]:flex-1">
                      <Link
                        href={item.href}
                        // Moving between the five places swaps the page rather than
                        // stacking it, as an app's tabs do: Back leaves the app's
                        // last screen instead of replaying every tab tapped.
                        replace
                        aria-current={active ? 'page' : undefined}
                        onClick={(e) => {
                          // Tapping the tab you are on takes you back to its top.
                          if (pathname === item.href) {
                            e.preventDefault();
                            window.scrollTo({ top: 0, behavior: 'smooth' });
                          }
                        }}
                        className={cn(
                          'group inline-flex min-h-11 items-center rounded-full font-medium',
                          'min-[47.5625rem]:px-3.5 min-[47.5625rem]:text-sm',
                          // Phones: the whole cell is the target, an icon over its name.
                          'max-[47.5rem]:min-h-[52px] max-[47.5rem]:w-full max-[47.5rem]:flex-col max-[47.5rem]:justify-center max-[47.5rem]:gap-0.5 max-[47.5rem]:rounded-2xl max-[47.5rem]:px-0 max-[47.5rem]:text-[11px] max-[47.5rem]:leading-none',
                          active
                            ? 'text-fg min-[47.5625rem]:bg-raised min-[47.5625rem]:shadow-soft max-[47.5rem]:text-kisa-deep max-[47.5rem]:font-bold'
                            : 'text-fg-2 hover:text-fg max-[47.5rem]:text-fg-3 max-[47.5rem]:font-semibold',
                        )}
                      >
                        <span
                          aria-hidden="true"
                          className={cn(
                            'max-[47.5rem]:grid hidden h-7 w-12 place-items-center rounded-full transition-colors',
                            active ? 'bg-kisa-soft' : 'group-active:bg-hover',
                          )}
                        >
                          <PlaceIcon name={item.icon} className="size-[22px]" />
                        </span>
                        <span className="max-[47.5rem]:max-w-full max-[47.5rem]:truncate">
                          {item.label}
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </nav>

            <span className="flex-1" />

            {/* The pill draws its own chrome, so a balance that cannot be read
                leaves no empty pill behind. */}
            <div className="min-[62.5rem]:inline-flex hidden shrink-0 items-center">{balance}</div>
            <CommandBar toggleClassName="max-[24.9375rem]:hidden" />
            <Bell
              unread={live ? unread : unreadAlerts}
              active={isActive(pathname, ['/alerts', '/activity', '/summary'])}
            />
            <YouMenu identity={shownIdentity} showAdmin={showAdmin} />
            <StopLink
              href="/stop"
              className="max-[29.9375rem]:pl-2.5 max-[29.9375rem]:pr-3 max-[29.9375rem]:gap-1.5 shrink-0"
            />
          </div>
        </header>
      </div>

      <main
        className={cn(
          'min-[47.5625rem]:px-6 mx-auto w-full flex-1 px-4 py-5',
          'max-w-[1180px] py-6',
        )}
      >
        {children}
      </main>

      {/* Room below the footer for the docked Kisa orb on a wide screen, and on
          phones for the tab bar, so neither ever sits on the footer text. Limits,
          Settings and Feedback live in the You menu, not here. */}
      <footer className="border-line-strong text-fg-3 max-[47.5rem]:pb-[calc(84px+env(safe-area-inset-bottom))] border-t pb-24">
        <div
          className={cn(
            'min-[47.5625rem]:px-6 mx-auto flex flex-wrap items-center gap-x-5 gap-y-1 px-4 py-2 text-xs',
            'max-w-[1180px]',
          )}
        >
          {footerFigures}
          <span className="ml-auto inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="bg-kisa size-1.5 rounded-full" />
            Paper · live prices · nothing here is real money
          </span>
        </div>
      </footer>
    </div>
  );
}
