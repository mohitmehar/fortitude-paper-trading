import { defineConfig, devices } from '@playwright/test';

import {
  API_ORIGIN,
  API_PORT,
  MAIL_PORT,
  PHONE_STATE_FILE,
  REPO,
  STANDIN_ORIGIN,
  STANDIN_PORT,
  STATE_FILE,
  WEB_ORIGIN,
  WEB_PORT,
  readDotenv,
} from './e2e/support/env';

/**
 * End-to-end tests, in two honest halves.
 *
 * **live** - the browser drives the web app, which proxies to the real api,
 * which runs the real engine on the real database. "Live" means the real
 * stack, not the internet: prices come from the venue fixture pack that
 * `e2e/support/serve_api.py` writes before the api starts, so this suite runs
 * with no network at all (CLAUDE.md, Testing). The trade card, the leverage
 * ladder, the margin toggle and every write action are tested here, because
 * those are the places a second implementation of the maths used to be able to
 * drift unseen. Needs Postgres (migrated) and the `uv` environment; the harness
 * syncs the instruments and backfills the candles itself.
 *
 * `FORTITUDE_E2E_VENUE=live` points the same suite at the venue's real public
 * feed. That is a by-hand workflow (`.github/workflows/e2e-live.yml`), never
 * the gate.
 *
 * **stand-in** - the same app started with `FORTITUDE_FIXTURES=1`, for the
 * screens with no api behind them yet (the workspace home, positions, the
 * agent, the rules list and the rest of what `lib/fixtures` still invents).
 * That flag is the only way to get invented numbers, it is set here by name,
 * and nothing in the live half can fall back to it. There is no money maths in
 * this half: the card, the ladder and the chart are not tested against fixtures
 * because they no longer have any.
 *
 * Both a desktop and a phone profile, because the handover marks some screens
 * desktop-first and others phone-first.
 */

const dotenv = readDotenv();

// Values the api and the sink must agree on, whatever .env says.
//
// The market-data feed is NOT set here. `serve_api.py` owns it: hermetic by
// default (a fixture pack plus a socket guard that refuses anything but
// loopback), live only when FORTITUDE_E2E_VENUE=live is in the environment,
// which the spread of process.env below carries through.
const apiEnv = {
  ...dotenv,
  ...(process.env as Record<string, string>),
  API_PORT: String(API_PORT),
  SMTP_HOST: '127.0.0.1',
  SMTP_PORT: String(MAIL_PORT),
  SERVICE_NAME: 'api',
  PYTHONUNBUFFERED: '1',
};

/**
 * The browser reaches localhost and nothing else.
 *
 * `app/layout.tsx` loads Inter from fonts.googleapis.com, so without this the
 * gate depends on Google answering - the same kind of dependency the fixture
 * pack removes from the api side. Chromium's resolver rules fail every other
 * name before a request is made, so the suite proves it needs no third party
 * instead of merely not noticing one. The font falls back to the system stack;
 * the layout assertions are on gutters and overflow, not on glyphs.
 */
const localhostOnly = [
  '--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE localhost , EXCLUDE 127.0.0.1',
];

const python = 'uv run python apps/web/e2e/support/serve_api.py';

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  /**
   * 60 s, not Playwright's 30. `next dev` compiles each route the first time it
   * is asked for, and a card build makes five engine calls. A slow first
   * compile is slow every time; a retry would hide a real hang, so there is
   * none.
   */
  timeout: 60_000,
  // A flaky trading test is worse than a failing one: it teaches people to
  // re-run rather than look. No retries, so flakiness has to be fixed.
  retries: 0,
  fullyParallel: true,
  // One worker for the live half would be slower and no safer; the specs below
  // do not share state. Modest parallelism keeps a 7.8 GB laptop alive.
  workers: 2,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [['github'], ['junit', { outputFile: 'e2e-results.xml' }]] : 'list',
  use: { trace: 'retain-on-failure', launchOptions: { args: localhostOnly } },
  projects: [
    {
      name: 'live-desktop',
      testDir: './e2e/live',
      use: { ...devices['Desktop Chrome'], baseURL: WEB_ORIGIN, storageState: STATE_FILE },
    },
    {
      name: 'live-phone',
      testDir: './e2e/live',
      // Its own trader: see PHONE_STATE_FILE in e2e/support/env.ts.
      use: { ...devices['Pixel 7'], baseURL: WEB_ORIGIN, storageState: PHONE_STATE_FILE },
    },
    {
      name: 'standin-desktop',
      testDir: './e2e/standin',
      use: { ...devices['Desktop Chrome'], baseURL: STANDIN_ORIGIN },
    },
    {
      name: 'standin-phone',
      testDir: './e2e/standin',
      use: { ...devices['Pixel 7'], baseURL: STANDIN_ORIGIN },
    },
  ],
  webServer: process.env.PLAYWRIGHT_NO_SERVER
    ? undefined
    : [
        {
          command: python,
          cwd: REPO,
          url: `${API_ORIGIN}/healthz`,
          env: apiEnv,
          // Always a fresh api: its rate limiter lives in memory, and the setup
          // files two access requests a run. A stale one answers 429.
          reuseExistingServer: false,
          // Longer than the web servers': this one writes the fixture pack and
          // ingests the catalogue and 500 bars a resolution before it answers
          // /healthz, so the suite never starts on an empty database.
          timeout: 240_000,
          stdout: 'pipe',
          stderr: 'pipe',
        },
        {
          command: `pnpm next dev --port ${WEB_PORT}`,
          url: WEB_ORIGIN,
          env: {
            FORTITUDE_API_ORIGIN: API_ORIGIN,
            FORTITUDE_NEXT_DIST: '.next',
            // Next phones home on first run otherwise, which is an outbound
            // call the gate neither needs nor should wait for.
            NEXT_TELEMETRY_DISABLED: '1',
          },
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
        },
        {
          command: `pnpm next dev --port ${STANDIN_PORT}`,
          url: STANDIN_ORIGIN,
          env: {
            FORTITUDE_FIXTURES: '1',
            FORTITUDE_API_ORIGIN: API_ORIGIN,
            FORTITUDE_NEXT_DIST: 'node_modules/.cache/next-standin',
            NEXT_TELEMETRY_DISABLED: '1',
          },
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
        },
      ],
});
