import { redirect } from 'next/navigation';

/**
 * The root route. `proxy.ts` answers `/` before this renders - signed out to
 * `/access` (S01), signed in to `/home` (S11) - so this only runs if the proxy
 * is bypassed, and then sign-in is the safe place to send anyone.
 */
export default function Root(): never {
  redirect('/access');
}
