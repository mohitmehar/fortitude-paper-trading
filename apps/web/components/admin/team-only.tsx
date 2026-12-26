import Link from 'next/link';

import { ApiError } from '@/lib/api/transport';

/**
 * The api answers an admin screen with 403 to a trader who is signed in but is
 * not on the team. That is not "sign in": he is. Say what is true.
 */
export function isNotTeam(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}

export function TeamOnly() {
  return (
    <section
      aria-label="Team only"
      className="rounded-card border-line-strong bg-raised shadow-card mt-2 max-w-xl border p-6"
    >
      <h1 className="text-[28px] font-bold leading-[1.1]">This page is for the team</h1>
      <p className="text-fg-2 mt-2 text-[15px]">
        You are signed in, and your account is fine. This screen is for the people who run
        Fortitude, so there is nothing for you to do here.
      </p>
      <Link
        href="/home"
        className="bg-accent hover:bg-accent-deep mt-4 inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold text-white"
      >
        Back to home
      </Link>
    </section>
  );
}
