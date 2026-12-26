import { unstable_rethrow } from 'next/navigation';

/** For `.catch(soft)` on a server read that may fail soft: Next's own control-flow errors
 * (dynamic bailout, redirect) are rethrown, anything else becomes null. */
export function soft(error: unknown): null {
  unstable_rethrow(error);
  return null;
}
