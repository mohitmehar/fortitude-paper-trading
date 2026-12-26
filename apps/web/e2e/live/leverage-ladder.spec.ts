import { expect, test } from '@playwright/test';

import { goldCard, slow } from '../support/live';

/**
 * Leverage variant D, the ladder, against the real api: the odds on screen are
 * counts the engine made from daily candles in the database, and the tests that
 * stub the endpoint prove the other half - that anything short of a real count
 * is "not known yet", never a number.
 */

const ROWS = /Leverage, most leverage first/;

/** The shape the api sends (`StopOddsOut`). */
const COUNT = {
  symbol: 'XAUTUSD',
  status: 'ok',
  stop_pct: '0.50',
  days_requested: 90,
  days_found: 90,
  hit_long: 28,
  hit_short: 11,
  message: null,
};
const NOT_ENOUGH = {
  ...COUNT,
  status: 'not_enough_history',
  days_found: 44,
  hit_long: null,
  hit_short: null,
  message: 'Not enough history.',
};

test('real odds: every row shows the count the engine itself returns for its stop', async ({
  page,
}) => {
  await page.goto(await goldCard(page, '&variant=D'));
  const rows = page.getByRole('list', { name: ROWS }).getByRole('button');
  await slow(rows).toHaveCount(4);

  // Not "odds not known yet": a count, on every row, from the database.
  await slow(page.locator('[data-odds="known"]')).toHaveCount(4);
  await expect(page.locator('[data-odds="unknown"]')).toHaveCount(0);
  await expect(page.locator('[data-odds="loading"]')).toHaveCount(0);
  await expect(page.locator('[data-bar="red"]')).toHaveCount(4);
  await expect(page.locator('body')).not.toContainText('Odds not known yet');

  // And each count is the engine's, not merely a count: ask the api the same
  // question the row asked and compare.
  for (let n = 0; n < 4; n += 1) {
    const row = rows.nth(n);
    const label = await row.locator('.sr-only').innerText();
    const stop = /Stop ([\d.]+) percent/.exec(label)?.[1];
    expect(stop, `row ${n} should name its stop distance`).toBeDefined();
    const answer = await page.request.get(
      `/api/v1/instruments/XAUTUSD/stop-odds?stop_pct=${stop}&days=90`,
    );
    expect(answer.status()).toBe(200);
    const body = (await answer.json()) as { status: string; days_found: number; hit_long: number };
    expect(body.status).toBe('ok');
    await expect(row).toContainText(`${body.hit_long} of ${body.days_found} days reached the stop`);
  }
  // The loss is the same figure on every row, in rupees.
  for (const n of [0, 1, 2, 3]) await expect(rows.nth(n)).toContainText('₹500');
  expect(await page.locator('body').innerText()).not.toMatch(/delta/i);
});

test('no history: no red bar, no count, and the row says the odds are not known', async ({
  page,
}) => {
  await page.route('**/api/v1/instruments/*/stop-odds*', (route) =>
    route.fulfill({ json: NOT_ENOUGH }),
  );
  await page.goto(await goldCard(page, '&variant=D'));
  const rows = page.getByRole('list', { name: ROWS }).getByRole('button');
  await slow(rows).toHaveCount(4);
  await slow(page.locator('[data-odds="unknown"]')).toHaveCount(4);
  await expect(page.locator('[data-bar="red"]')).toHaveCount(0);
  // The GREEN bar goes too, and that is the assertion worth having: drawn on
  // its own it argues that more leverage is better, the opposite of this
  // screen's purpose.
  await expect(page.locator('[data-bar="green"]')).toHaveCount(0);
  await expect(rows.first()).toContainText('Odds not known yet');
  await expect(rows.first()).toContainText('your way pays');
  await expect(rows.first()).not.toContainText(/\d+ of \d+/);
  await expect(page.getByText('dipping through the stop first')).toBeVisible();
});

for (const [name, fulfil] of [
  ['the endpoint missing (404)', { status: 404, json: { detail: 'not wired' } }],
  ['the api failing (500)', { status: 500, json: { detail: 'boom' } }],
  ['a count that is not a whole number', { json: { ...COUNT, hit_long: 3.5 } }],
  ['a count above the days counted', { json: { ...COUNT, hit_long: 91 } }],
  ['a count for the wrong side only', { json: { ...COUNT, hit_long: null } }],
  ['the old guessed shape', { json: { status: 'ok', hits: 28, windows: 90 } }],
  ['something that is not JSON', { status: 200, body: 'oops', contentType: 'text/plain' }],
] as const) {
  test(`${name} is the same as no history, never a number`, async ({ page }) => {
    await page.route('**/api/v1/instruments/*/stop-odds*', (route) => route.fulfill(fulfil));
    await page.goto(await goldCard(page, '&variant=D'));
    await slow(page.locator('[data-odds="unknown"]')).toHaveCount(4);
    await expect(page.locator('[data-bar="red"]')).toHaveCount(0);
    await expect(page.locator('[data-bar="green"]')).toHaveCount(0);
    await expect(page.getByText(/\d+ of \d+ days reached the stop/)).toHaveCount(0);
  });
}

test('a real count draws the red bar with its count', async ({ page }) => {
  await page.route('**/api/v1/instruments/*/stop-odds*', (route) => route.fulfill({ json: COUNT }));
  await page.goto(await goldCard(page, '&variant=D'));
  await slow(page.locator('[data-bar="red"]')).toHaveCount(4);
  await slow(page.getByText('28 of 90').first()).toBeVisible();
});

test('keyboard: reachable, focus visible, Enter picks a row and sets the stop', async ({
  page,
}) => {
  await page.goto(await goldCard(page, '&variant=D'));
  const first = page.getByRole('list', { name: ROWS }).getByRole('button').first();
  await slow(first).toBeVisible();
  await first.focus();
  await expect(first).toBeFocused();
  const outline = await first.evaluate((el) => getComputedStyle(el).outlineStyle);
  expect(outline).not.toBe('none');

  await expect(page.getByText('Pick a leverage below. It sets your stop.')).toBeVisible();
  await page.keyboard.press('Enter');
  await slow(first).toHaveAttribute('aria-pressed', 'true');
  await slow(page.getByText('Pick a leverage below. It sets your stop.')).toHaveCount(0);
});

test('fits the phone with a 16px gutter and no sideways scroll', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto(await goldCard(page, '&variant=D'));
  const ladder = page.getByRole('list', { name: ROWS });
  await slow(ladder).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  const box = await ladder.boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(16 - 0.5);
  expect(box!.x + box!.width).toBeLessThanOrEqual(375 - 16 + 0.5);
});
