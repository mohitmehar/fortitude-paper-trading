import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';

import {
  API_ORIGIN,
  STANDIN_ORIGIN,
  WEB_ORIGIN,
  E2E_NAME,
  PHONE_STATE_FILE,
  RESET_STATE_FILE,
  RUNS_STATE_FILE,
  SEED_FILE,
  STATE_FILE,
  type Seed,
} from './support/env';
import {
  SESSION_COOKIE,
  type MailSink,
  type Session,
  createUser,
  finishOnboarding,
  pendingRequests,
  requestAccess,
  signIn,
  startMailSink,
} from './support/session';
import { strategy } from './support/strategy';

/**
 * Before the live specs: sign in as a real trader, finish onboarding, wait for
 * a fresh price, and seed what the write-action specs act on.
 *
 * Playwright has already started the api and the web servers by now, and the
 * api has already written its venue fixture pack and ingested the catalogue and
 * the candles (`support/serve_api.py`). The mail sink stays up until the run
 * ends, because approving an access request emails an invite and that send must
 * succeed for the api to say it did.
 */

async function waitForFreshPrice(cookie: string): Promise<void> {
  const deadline = Date.now() + 60_000;
  let last = 'no answer';
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${API_ORIGIN}/v1/instruments`, {
        headers: { cookie: `${SESSION_COOKIE}=${cookie}` },
      });
      const body = (await response.json()) as {
        instruments?: { symbol: string; mark_age_seconds: number | null }[];
      };
      const gold = body.instruments?.find((i) => i.symbol === 'XAUTUSD');
      last = JSON.stringify(gold);
      if (gold?.mark_age_seconds != null && gold.mark_age_seconds <= 15) return;
    } catch {
      last = 'the api did not answer';
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(
    `no fresh price within a minute (${last}). The api's price pump re-ingests ` +
      'every second, so this means the pump is failing or the instruments were ' +
      "never synced - read the api server's output.",
  );
}

/**
 * A signed-in trader who has walked through onboarding. The user must exist
 * already: create every user before the first api call (see globalSetup).
 */
async function newTrader(sink: MailSink, email: string): Promise<Session> {
  const session = await signIn(sink, email);
  await finishOnboarding(session);
  return session;
}

/** A Playwright storage state holding just this trader's session cookie. */
function storageState(session: Session): string {
  return JSON.stringify({
    cookies: [
      {
        name: SESSION_COOKIE,
        value: session.cookie,
        domain: '127.0.0.1',
        path: '/',
        expires: -1,
        httpOnly: true,
        secure: false,
        sameSite: 'Lax',
      },
    ],
    origins: [],
  });
}

export default async function globalSetup(): Promise<() => Promise<void>> {
  const sink = await startMailSink();

  // A fresh trader each run: the api allows five sign-in codes an hour per
  // address, and a suite that signs in as one address runs out.
  const run = Date.now().toString(36);
  // The phone profile's own trader: the engine allows one open trade per
  // instrument per trader, so two profiles placing gold as one trader would
  // have the second refused (PHONE_STATE_FILE in support/env.ts). And one for
  // the paper reset, which closes every open trade (RESET_STATE_FILE).
  const emails = {
    desktop: `e2e-${run}@fortitude.test`,
    phone: `e2e-phone-${run}@fortitude.test`,
    reset: `e2e-reset-${run}@fortitude.test`,
    runs: `e2e-runs-${run}@fortitude.test`,
  };
  // Every user first, then every sign-in. `createUser` spawns a Python process
  // that takes seconds; uvicorn drops a keep-alive connection idle for 5 s, and
  // Node's fetch then reuses the dead socket and fails with ECONNRESET. Doing
  // the slow spawns before the first api call keeps the calls back to back.
  for (const email of Object.values(emails)) createUser(email, E2E_NAME);
  strategy('list');
  const session = await newTrader(sink, emails.desktop);
  const phone = await newTrader(sink, emails.phone);
  const reset = await newTrader(sink, emails.reset);
  const runs = await newTrader(sink, emails.runs);
  await waitForFreshPrice(session.cookie);

  const seed: Seed = {
    approveEmail: `approve-${run}@fortitude.test`,
    declineEmail: `decline-${run}@fortitude.test`,
    revokeEmail: `revoke-${run}@fortitude.test`,
    runsEmail: emails.runs,
  };
  // Three requests an hour per address is the api's limit. If it is spent,
  // use requests already waiting rather than failing the whole run.
  const made = [
    (await requestAccess(seed.approveEmail, 'Asha Approve')) ? seed.approveEmail : null,
    (await requestAccess(seed.declineEmail, 'Dev Decline')) ? seed.declineEmail : null,
  ];
  const spare = (await pendingRequests(session)).filter((e) => !made.includes(e));
  seed.approveEmail = made[0] ?? spare.shift() ?? '';
  seed.declineEmail = made[1] ?? spare.shift() ?? '';
  createUser(seed.revokeEmail, 'Rae Revoke');

  mkdirSync(dirname(STATE_FILE), { recursive: true });
  writeFileSync(SEED_FILE, JSON.stringify(seed));
  writeFileSync(STATE_FILE, storageState(session));
  writeFileSync(PHONE_STATE_FILE, storageState(phone));
  writeFileSync(RESET_STATE_FILE, storageState(reset));
  writeFileSync(RUNS_STATE_FILE, storageState(runs));

  // Warm the dev server's first compile of the heaviest screens, so the first
  // spec to open one does not spend its 25-second budget on the compiler. A
  // slow or failed warm-up changes nothing: the specs still wait for what they
  // need. Nothing here is an assertion.
  const cookie = `${SESSION_COOKIE}=${session.cookie}`;
  for (const path of [
    '/trade/card?instrument=gold&side=buy&max_loss=50000&stop=1&order_type=market',
    '/trade/ticket',
    '/positions',
    '/orders',
    '/orders/warm-up/why',
    '/trade/chart/gold',
    '/alerts',
    '/settings',
    // The routes the ladder and the card ask for on load compile on first use too.
    '/api/v1/leverage/context?instrument=gold&side=buy&stop=1&variant=D',
    // Simple trade and the chart ask for a sized card the moment they open; a GET
    // is refused, but it compiles the route.
    '/api/v1/cards/preview',
    '/api/v1/cards/sized',
    '/api/v1/candles?symbol=gold&resolution=1m',
    '/api/v1/instruments/XAUTUSD/stop-odds?stop_pct=1&days=90',
    '/api/v1/market-context?instrument=gold',
    '/api/v1/positions',
  ]) {
    try {
      await fetch(`${WEB_ORIGIN}${path}`, {
        headers: { cookie },
        redirect: 'manual',
        signal: AbortSignal.timeout(120_000),
      });
    } catch {
      /* not an assertion */
    }
  }
  // The stand-in build has its own compiler cache: warm the alert redirect and
  // the order trace it lands on.
  for (const path of ['/alerts/al-2', '/orders/FT-1124-0047/why', '/limits', '/rules']) {
    try {
      await fetch(`${STANDIN_ORIGIN}${path}`, {
        headers: { cookie },
        signal: AbortSignal.timeout(120_000),
      });
    } catch {
      /* not an assertion */
    }
  }

  return async () => {
    await sink.close();
  };
}
