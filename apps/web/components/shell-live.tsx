'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useState } from 'react';

import { readStopState } from '@/lib/api/actions';
import { pollWhileVisible } from '@/lib/visible';

/**
 * What the signed-in frame reads from the api in the browser: who is signed in
 * (for the initial and the staff-only menu entry), how many alerts are unread,
 * whether he has pressed STOP, and a nudge to read the wallet again after he
 * trades. Each is a read; nothing here writes or decides anything.
 *
 * A read that fails shows nothing rather than a guess: no avatar initial, no
 * badge, no banner. Every figure the frame draws is one the api just stated.
 */

/** Fired on `window` when something he just did may have changed his money. */
export const ACCOUNT_CHANGED = 'fortitude:account-changed';

/** Tell the frame to read the wallet, alerts and pause state again. */
export function notifyAccountChanged(): void {
  window.dispatchEvent(new Event(ACCOUNT_CHANGED));
}

/** The writes that move money, a position, an order or the pause. */
const MONEY_WRITES = /^\/api\/v1\/(orders|positions|stop|paper-account)(\/|$)/;
/** Reads that only price something, or answer a question, move nothing. */
const NOT_MONEY = /(preview|close-preview)\/?$/;

/**
 * Watches the browser's own writes. A successful order, close, stop move or
 * STOP means the header balance and the pause banner are out of date, so this
 * tells them to read again - the one place that sees every screen's writes,
 * without each screen having to remember to say so.
 */
export function useWatchMoneyWrites(): void {
  useEffect(() => {
    const original = window.fetch;
    const watched: typeof window.fetch = async (input, init) => {
      const response = await original(input, init);
      try {
        const method = (
          init?.method ?? (input instanceof Request ? input.method : 'GET')
        ).toUpperCase();
        if (method !== 'GET' && response.ok) {
          const raw = input instanceof Request ? input.url : String(input);
          const path = new URL(raw, window.location.origin).pathname;
          if (MONEY_WRITES.test(path) && !NOT_MONEY.test(path)) {
            notifyAccountChanged();
            // The engine settles a fill a moment after the api answers.
            window.setTimeout(notifyAccountChanged, 1500);
          }
        }
      } catch {
        // Watching must never break the write itself.
      }
      return response;
    };
    window.fetch = watched;
    return () => {
      if (window.fetch === watched) window.fetch = original;
    };
  }, []);
}

export interface ShellMe {
  /** Null until the api has answered, or when it could not. */
  role: string | null;
  email: string | null;
  /** The first name he gave, when `/v1/me` sends it; the avatar uses it before the address. */
  firstName: string | null;
  /**
   * The step of sign-up he still has to do (`notice`, `terms`, `decide`), or
   * `done`. Null until the api has answered. A trader who left setup halfway
   * has no paper account yet, so every screen would fail; the shell sends him
   * back to `/access`, which resumes at this step.
   */
  nextStep: string | null;
}

const NOBODY: ShellMe = { role: null, email: null, firstName: null, nextStep: null };

/** `GET /v1/me`, once. The role and address are the api's. */
export function useShellMe(enabled: boolean): ShellMe {
  const [me, setMe] = useState<ShellMe>(NOBODY);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    fetch('/api/v1/me', { cache: 'no-store' })
      .then(async (response) => (response.ok ? ((await response.json()) as unknown) : null))
      .then((body) => {
        if (cancelled || typeof body !== 'object' || body === null) return;
        const { role, email, first_name, next_step } = body as {
          role?: unknown;
          email?: unknown;
          first_name?: unknown;
          next_step?: unknown;
        };
        setMe({
          role: typeof role === 'string' ? role : null,
          email: typeof email === 'string' && email !== '' ? email : null,
          firstName: typeof first_name === 'string' && first_name.trim() !== '' ? first_name : null,
          nextStep: typeof next_step === 'string' ? next_step : null,
        });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [enabled]);
  return me;
}

/**
 * True when he left sign-up halfway and should be sent back to finish it.
 * Only a step the api named counts: no answer yet, or an answer without the
 * field, keeps him where he is.
 */
export function setupLeftHalfway(me: Pick<ShellMe, 'nextStep'>): boolean {
  return me.nextStep !== null && me.nextStep !== 'done';
}

/** "V" from "vikram@example.com"; null when there is no address to read. */
export function initialOf(email: string | null): string | null {
  if (email === null) return null;
  const first = Array.from(email.trim())[0];
  return first === undefined ? null : first.toLocaleUpperCase('en-IN');
}

/** Alerts he has not opened, read again on each screen and after he trades. */
export function useUnreadAlerts(enabled: boolean): number {
  const pathname = usePathname();
  const [unread, setUnread] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const read = () => {
      fetch('/api/v1/alerts?limit=50', { cache: 'no-store' })
        .then(async (response) => (response.ok ? ((await response.json()) as unknown) : null))
        .then((body) => {
          if (cancelled || typeof body !== 'object' || body === null) return;
          const count = (body as { unread?: unknown }).unread;
          if (typeof count === 'number' && Number.isInteger(count) && count >= 0) setUnread(count);
        })
        .catch(() => undefined);
    };
    read();
    const stop = pollWhileVisible(read, 60_000);
    window.addEventListener(ACCOUNT_CHANGED, read);
    return () => {
      cancelled = true;
      stop();
      window.removeEventListener(ACCOUNT_CHANGED, read);
    };
  }, [enabled, pathname]);
  return unread;
}

/**
 * After STOP, every screen says so, with the way back (`/stop` is where it is
 * resumed). Fortitude's own pause has its own banner (`PausedBanner`) and no
 * resume for him, so this stays quiet then. On `/stop` itself the screen is
 * the message.
 */
export function StoppedBanner({ enabled }: { enabled: boolean }) {
  const pathname = usePathname();
  const [stopped, setStopped] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const read = () => {
      readStopState().then(
        (state) => {
          if (!cancelled) setStopped(state !== null && state.stopped && !state.byPlatform);
        },
        () => undefined,
      );
    };
    read();
    window.addEventListener(ACCOUNT_CHANGED, read);
    return () => {
      cancelled = true;
      window.removeEventListener(ACCOUNT_CHANGED, read);
    };
  }, [enabled, pathname]);

  if (!stopped || pathname === '/stop') return null;
  return (
    <p
      role="status"
      data-stopped-banner=""
      className="border-down/45 bg-risk-band text-fg border-b px-4 py-2 text-center text-[13px]"
    >
      <span className="font-medium">Everything is paused.</span> Nothing new will open until you
      resume.{' '}
      <Link href="/stop" className="text-link hover:text-link-hover font-medium underline">
        Go to resume
      </Link>
    </p>
  );
}
