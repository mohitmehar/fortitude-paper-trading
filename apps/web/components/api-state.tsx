import { Callout } from '@fortitude/ui';
import Link from 'next/link';

import { ApiError, ApiUnreachable } from '@/lib/api/transport';
import { WireError } from '@/lib/api/wire';

/**
 * What a screen shows when it could not read.
 *
 * The rule is that a screen says what is true. A figure it could not fetch is
 * never drawn from a fixture and never drawn as a zero: a trader who sees
 * "₹0 lost today" because a request failed has been told something false about
 * his own account, which is worse than an empty screen.
 *
 * Four honest states, in the order they are worth distinguishing:
 *
 * - **Refused by design (503).** The api is up and telling us a part of it is
 *   not wired. `/v1/rules/readback` is the one in this build - reading a
 *   plain-words rule is a model call and the api holds no model key - and the
 *   sentence shown is `fortitude_api.copy`'s own, not ours.
 * - **Not signed in (401).** Every trader route needs a session.
 * - **Not for this account (403).** He is signed in and the api said no, as it
 *   does for a staff-only screen. Saying "sign in" to someone who is signed in
 *   is wrong, so this says whose screen it is.
 * - **Setup not finished (403, code `gate`).** He left sign-up halfway, so
 *   this links to the step he left.
 * - **Unreachable.** The api is not running, or `FORTITUDE_API_ORIGIN` points
 *   somewhere else.
 * - **Answered something we could not read.** A `WireError` names the field,
 *   because a screen silently rendering `undefined` is the failure this whole
 *   boundary exists to prevent.
 */

/** He left setup halfway: `/access` picks it up at the step he left. */
export function setupUnfinished(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'gate';
}

export function ContinueSetup() {
  return (
    <Link href="/access" className="inline-flex min-h-11 items-center underline">
      Continue setup
    </Link>
  );
}

export function apiStateMessage(error: unknown): { title: string; detail: string } {
  if (error instanceof ApiError) {
    if (setupUnfinished(error)) {
      return {
        title: 'Finish setting up first',
        detail: 'A few steps are left before your paper account is ready.',
      };
    }
    if (error.unavailable) {
      return {
        title: 'Not available yet',
        detail: error.detail ?? 'This part is not wired in this build.',
      };
    }
    if (error.status === 403 && error.path.includes('/admin')) {
      return {
        title: 'Staff only',
        detail:
          'This screen is for the people who run Fortitude. Nothing on it is about your account.',
      };
    }
    if (error.status === 401) {
      return {
        title: 'Sign in to see this',
        detail: 'This screen reads your own account, so it needs a session.',
      };
    }
    return {
      title: 'This could not be loaded',
      detail: error.detail ?? `The server answered ${error.status}.`,
    };
  }
  if (error instanceof ApiUnreachable) {
    return {
      title: 'Cannot reach the server',
      detail: 'Nothing is shown rather than something out of date. Try again in a moment.',
    };
  }
  if (error instanceof WireError) {
    return {
      title: 'This could not be read',
      detail: `The server sent something unexpected (${error.path}). Nothing is shown rather than a figure that might be wrong.`,
    };
  }
  return {
    title: 'This could not be loaded',
    detail: 'Nothing is shown rather than something out of date. Try again in a moment.',
  };
}

/**
 * The honest state, as a region with a stable accessible name.
 *
 * `aria-label` is fixed wording the design never displays, so a spec can hold
 * it while the sentences stay free to change.
 */
export function ApiState({ error }: { error: unknown }) {
  const { title, detail } = apiStateMessage(error);
  return (
    <section aria-label="Could not load" className="max-w-3xl">
      <Callout tone="warning">
        <span className="font-medium">{title}</span> · {detail}
        {setupUnfinished(error) ? (
          <>
            {' '}
            <ContinueSetup />
          </>
        ) : null}
      </Callout>
    </section>
  );
}
