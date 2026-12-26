import { existsSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

/**
 * The ports and names the end-to-end run shares between the Playwright config,
 * the global setup and the specs.
 *
 * Port 3000 is held by something else on the machines this runs on, so the web
 * port comes from `PLAYWRIGHT_PORT` (3123 by convention). The api gets its own
 * port, and so does the mail sink, so a running `make dev` is never disturbed.
 */

export const REPO = resolve(__dirname, '../../../..');

export const WEB_PORT = Number(process.env.PLAYWRIGHT_PORT ?? 3123);
/** The same app with `FORTITUDE_FIXTURES=1`, for the screens with no api behind them yet. */
export const STANDIN_PORT = WEB_PORT + 1;
export const API_PORT = Number(process.env.PLAYWRIGHT_API_PORT ?? 8123);
export const MAIL_PORT = Number(process.env.PLAYWRIGHT_MAIL_PORT ?? 2525);

export const API_ORIGIN = `http://127.0.0.1:${API_PORT}`;
export const WEB_ORIGIN = `http://127.0.0.1:${WEB_PORT}`;
export const STANDIN_ORIGIN = `http://127.0.0.1:${STANDIN_PORT}`;

/** The one trader the browser tests sign in as. Idempotent: created if missing. */

export const E2E_NAME = 'E2E Trader';

// Outside the repo on purpose: a session cookie does not belong in the tree, and
// the formatter should not be asked about generated JSON.
const RUN_DIR = join(tmpdir(), 'fortitude-e2e');
export const STATE_FILE = join(RUN_DIR, 'state.json');
/**
 * The phone profile signs in as a trader of its own. The engine allows one open
 * trade per instrument per trader (`ALREADY_OPEN`), so when both profiles
 * placed gold as one trader, whichever slid second was refused - correctly -
 * and its "sliding places a real order" spec failed. Two traders keep the
 * profiles from sharing an account, which is what they should never have done.
 */
export const PHONE_STATE_FILE = join(RUN_DIR, 'state-phone.json');
/**
 * The paper-reset spec's trader. A reset closes every open trade, so run as the
 * desktop trader it raced the place-order spec - closing the position that spec
 * was about to read back - and found open trades to acknowledge that it did not
 * expect. An account nobody else trades on keeps both specs honest.
 */
export const RESET_STATE_FILE = join(RUN_DIR, 'state-reset.json');
/** The strategy-run spec's trader: it opens and closes gold, so nobody shares it. */
export const RUNS_STATE_FILE = join(RUN_DIR, 'state-runs.json');
export const SEED_FILE = join(RUN_DIR, 'seed.json');
/**
 * Every code the mail sink received, one JSON line each, so a spec in a worker
 * process can read a code the global setup's sink caught.
 */
export const MAIL_FILE = join(RUN_DIR, 'mail.jsonl');

/** What the setup seeds for the write-action specs to act on. */
export interface Seed {
  approveEmail: string;
  declineEmail: string;
  revokeEmail: string;
  /** The trader `RUNS_STATE_FILE` signs in as. */
  runsEmail: string;
}

/** `.env` as `KEY=value` pairs, for the processes Playwright starts. */
export function readDotenv(): Record<string, string> {
  const path = join(REPO, '.env');
  if (!existsSync(path)) return {};
  const out: Record<string, string> = {};
  for (const raw of readFileSync(path, 'utf8').split('\n')) {
    const line = raw.trim();
    if (line === '' || line.startsWith('#')) continue;
    const eq = line.indexOf('=');
    if (eq === -1) continue;
    let value = line.slice(eq + 1);
    if (!/^\s*['"]/.test(value)) {
      const hash = value.search(/(^|\s)#/);
      if (hash !== -1) value = value.slice(0, hash);
    }
    out[line.slice(0, eq).trim()] = value.trim().replace(/^(['"])(.*)\1$/, '$2');
  }
  return out;
}
