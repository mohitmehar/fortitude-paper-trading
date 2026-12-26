import { readFileSync } from 'node:fs';

import { expect, test, type Page } from '@playwright/test';

import { RUNS_STATE_FILE, SEED_FILE, type Seed } from '../support/env';
import { slow } from '../support/live';
import { strategy } from '../support/strategy';

/**
 * A switched-on strategy, from the slide to the exit, for each of his two
 * choices (ADR 0015). The signal is written by a stand-in for the worker; the
 * card, the checks, the paper trade and the exit are the real engine's.
 */

const SLUG = 'gold-trend-quick-exit';
const NAME = 'Gold trend, quick exit';

test.use({ storageState: RUNS_STATE_FILE });
// Both tests run gold on one account, and one market takes one run at a time.
test.describe.configure({ mode: 'serial' });

const email = () => (JSON.parse(readFileSync(SEED_FILE, 'utf8')) as Seed).runsEmail;

async function switchOn(page: Page, choice: RegExp): Promise<void> {
  await page.goto(`/strategies/${SLUG}/switch-on`);
  // Asking first is what he gets unless he picks otherwise.
  await slow(page.getByRole('radio', { name: /Ask me each time/ })).toBeChecked();
  await page.getByRole('radio', { name: choice }).check();
  const slide = page.getByRole('button', { name: /Slide to switch on/ });
  await slow(slide).toBeEnabled();
  await slide.focus();
  await page.keyboard.press('Enter');
  await slow(page.getByRole('status').filter({ hasText: /Switched on/ })).toBeVisible();
}

async function openTrades(page: Page): Promise<number> {
  const response = await page.request.get('/api/v1/positions');
  expect(response.status()).toBe(200);
  return ((await response.json()) as { positions: unknown[] }).positions.length;
}

/** Reads the screen again until the engine has caught up with the signal. */
async function automateSays(page: Page, words: RegExp): Promise<void> {
  await expect(async () => {
    await page.goto('/automate');
    await expect(page.getByRole('listitem').filter({ hasText: NAME }).first()).toContainText(
      words,
      { timeout: 3_000 },
    );
  }).toPass({ timeout: 40_000 });
}

async function switchOff(page: Page): Promise<void> {
  await page.getByRole('button', { name: `Switch off ${NAME}` }).click();
  await page.getByRole('button', { name: 'Yes, switch it off' }).click();
  // The question goes once the server has answered; then the row goes with the refresh.
  await slow(page.getByRole('group', { name: `Switch off ${NAME}?` })).toHaveCount(0);
  await slow(page.getByRole('button', { name: `Pause ${NAME}` })).toHaveCount(0);
}

test.beforeEach(async ({ page, isMobile }) => {
  test.skip(isMobile, 'one trader, one market: one profile is enough');
  test.setTimeout(150_000);
  const response = await page.request.get('/api/v1/instruments');
  const { instruments } = (await response.json()) as {
    instruments: { symbol: string; market_open: boolean }[];
  };
  const gold = instruments.find((i) => i.symbol === 'XAUTUSD');
  test.skip(gold?.market_open !== true, 'Gold is shut right now, so nothing can be placed.');
});

test('"Place trades for me" opens one protected trade and its exit rule closes it', async ({
  page,
}) => {
  await switchOn(page, /Place trades for me/);
  await automateSays(page, /Places trades for you/);
  expect(await openTrades(page)).toBe(0);

  strategy('signal', email(), 'entry');
  await automateSays(page, /The trade was placed/);
  expect(await openTrades(page)).toBe(1);
  await page.goto('/positions');
  await slow(page.getByRole('article').filter({ hasText: 'Protected' }).first()).toBeVisible();

  strategy('signal', email(), 'exit');
  await automateSays(page, /The trade was closed/);
  expect(await openTrades(page)).toBe(0);
  await switchOff(page);
});

test('"Ask me each time" places nothing until he slides', async ({ page }) => {
  await switchOn(page, /Ask me each time/);
  strategy('signal', email(), 'entry');
  await automateSays(page, /Waiting for you until/);
  expect(await openTrades(page)).toBe(0);

  await page.getByRole('link', { name: `Review trade from ${NAME}` }).click();
  const card = page.getByRole('article', { name: /Trade card/ });
  const slide = card.getByRole('button', { name: /Slide to place/ });
  await slow(slide).toBeEnabled();
  await slide.focus();
  await page.keyboard.press('Enter');
  await slow(card.getByRole('status')).toContainText('Your stop is in place at');
  expect(await openTrades(page)).toBe(1);

  strategy('signal', email(), 'exit');
  await automateSays(page, /The trade was closed/);
  expect(await openTrades(page)).toBe(0);
  await switchOff(page);
});
