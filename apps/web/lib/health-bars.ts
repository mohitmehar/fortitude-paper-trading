/**
 * The bar each health signal is judged against, for S33.
 *
 * `GET /v1/admin/health` sends a `key`, a `label`, a `status` and a `value`,
 * and **not the bar**: the thresholds live in `admin_reports` as
 * `RECONCILE_RED`, `PRICE_GREEN`, `PRICE_RED`, `HEARTBEAT_RED` and
 * `ALERT_QUEUE_RED`. The status already carries the verdict, so nothing on the
 * screen is computed from these - they are the sentence that says *why* a row
 * is red, which is the difference between a panel an admin can act on and a
 * row of colours.
 *
 * Mirrored, so they can drift: a threshold changed in `admin_reports` would not
 * change this list, and the panel would describe a bar the server no longer
 * uses. Filed in `docs/schema-requests/module-4.md` section 11 - the health
 * route should send each row's bar with it.
 */

const BARS: Readonly<Record<string, string>> = {
  unprotected: 'Must be 0',
  engine: 'Within 2 min',
  worker: 'Within 2 min',
  reconcile: 'Under 30 s',
  alert_queue: 'Under 60 s',
  devices_failing: 'Must be 0',
  causes: 'Must be 0',
};

/** A feed row's key is `feed:<symbol>`, so it is matched by prefix. */
export function barFor(key: string): string | undefined {
  if (key.startsWith('feed:')) return 'Under 10 s';
  return BARS[key];
}
