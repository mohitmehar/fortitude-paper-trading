/**
 * Sign out, from the You menu.
 *
 * `POST /v1/auth/logout` through the app's own same-origin write proxy, which
 * carries the session cookie and adds the CSRF token (the api refuses the call
 * without it). The api ends the session and clears the cookie; the browser
 * then lands on `/access` with a full page load, so nothing of the signed-in
 * screens (their state, their cached reads) is left in memory on a shared phone.
 *
 * It only reports success when the api said so. If the api cannot be reached
 * the trader is told he is still signed in - never shown a signed-out screen
 * while his session is alive.
 */

export type SignOutOutcome = { ok: true } | { ok: false; message: string };

/** What the Sign out button says went wrong, in words. */
const COULD_NOT = 'Could not sign you out. You are still signed in. Try again.';

/** The one place a signed-in tab leaves: sign-in, with the page reloaded clean. */
function leave(): void {
  try {
    window.sessionStorage.clear();
  } catch {
    // Storage blocked: nothing to clear.
  }
  // A full page load on purpose: a client-side push would keep the signed-in
  // screens' state and cached reads in memory.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign('/access');
}

export async function endSessionAndLeave(): Promise<SignOutOutcome> {
  let response: Response;
  try {
    response = await fetch('/api/v1/auth/logout', { method: 'POST', cache: 'no-store' });
  } catch {
    return { ok: false, message: COULD_NOT };
  }
  // 204 is the api's answer. A 401 means the session was already gone, which is
  // the state he asked for.
  if (response.status === 204 || response.status === 401) {
    leave();
    return { ok: true };
  }
  return { ok: false, message: COULD_NOT };
}

/**
 * Settings' "Sign out" for this device: the same call, leaving the page to the
 * caller. Kept so the settings screen can show its own busy and error states.
 */
export type SignOutResult = SignOutOutcome;

export async function signOutHere(): Promise<SignOutResult> {
  let response: Response;
  try {
    response = await fetch('/api/v1/auth/logout', { method: 'POST', cache: 'no-store' });
  } catch {
    return { ok: false, message: COULD_NOT };
  }
  if (response.ok || response.status === 401) return { ok: true };
  return { ok: false, message: COULD_NOT };
}
