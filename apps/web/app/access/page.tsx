import type { Metadata } from 'next';
import { Suspense } from 'react';

import { AccessEntry } from './access-entry';

export const metadata: Metadata = { title: 'Sign in · Fortitude' };

/**
 * S01-S05: the signed-out entry and onboarding, as a conversation with Kisa.
 *
 * Outside the `(app)` group on purpose: there is no STOP here because there is
 * nothing to stop until he is signed in and has an account.
 */
export default function AccessPage() {
  return (
    <Suspense fallback={null}>
      <AccessEntry />
    </Suspense>
  );
}
