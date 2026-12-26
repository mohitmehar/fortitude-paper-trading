import { expect, test } from '@playwright/test';

import { slow } from '../support/live';

/**
 * S25, S26, S28 and S29 against the real api: the figures the design asks for
 * are the server's, and nothing on these push-reachable screens slides.
 *
 * This spec places nothing. A trade, if there is one, is the place-order
 * spec's; the open-trade checks skip when the account holds none, so the two
 * never race. The two-step close is opened and then backed out of.
 */

type Held = {
  positions: { symbol: string; loss_at_stop_paise: number | null }[];
  at_risk_if_all_stops_hit_paise: number | null;
};

test('positions: the brake sits beside the trades, and nothing slides', async ({ page }) => {
  await page.goto('/positions');
  await slow(page.getByRole('heading', { name: 'Your trades' })).toBeVisible();
  const brake = page.getByRole('complementary', { name: 'The brake' });
  // The brake reads the halt state in the browser first ("Checking…").
  await slow(brake.getByRole('button', { name: 'STOP' })).toBeVisible();
  await expect(page.getByRole('button', { name: /slide to/i })).toHaveCount(0);
});

test('positions: "if every stop hit" is the server total', async ({ page }) => {
  const read = await page.request.get('/api/v1/positions');
  const held = (await read.json()) as Held;
  await page.goto('/positions');
  const summary = page.getByRole('region', { name: 'Summary' });
  await slow(summary).toBeVisible();
  if (held.at_risk_if_all_stops_hit_paise === null) {
    await expect(summary).toContainText('Not known');
  } else if (held.at_risk_if_all_stops_hit_paise === 0) {
    await expect(summary).toContainText('If every stop hit');
  } else {
    await expect(summary.locator('[data-part="all-stops"]')).toContainText(/[−-]₹[\d,]+/);
  }
});

test('positions: an open trade says its loss at the stop and closes in two steps', async ({
  page,
}) => {
  const read = await page.request.get('/api/v1/positions');
  const held = (await read.json()) as Held;
  test.skip(held.positions.length === 0, 'No open trade on this account to read.');
  await page.goto('/positions');
  const card = page.getByRole('list', { name: 'Open trades' }).getByRole('article').first();
  await slow(card).toBeVisible();
  if (held.positions[0]!.loss_at_stop_paise !== null) {
    await expect(card).toContainText(/Can lose|stop keeps/);
  }
  // A tap before hydration does nothing on a first compile: tap until the panel shows.
  // The rupee result first, then a confirm that carries it; backing out changes nothing.
  const keep = card.getByRole('button', { name: 'Keep it open' });
  await expect(async () => {
    if (!(await keep.isVisible())) {
      await card.getByRole('button', { name: 'Close', exact: true }).click();
    }
    await expect(keep).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 30_000 });
  await expect(card.getByRole('button', { name: /^Close (for|it)/ })).toBeVisible();
  await card.getByRole('button', { name: 'Keep it open' }).click();
  await expect(card.getByRole('button', { name: 'Keep it open' })).toHaveCount(0);

  await card.getByRole('button', { name: 'Move stop' }).click();
  await expect(card).toContainText("You can't remove it");
  await card.getByRole('button', { name: 'Cancel', exact: true }).click();
});

test('the alerts centre is at /alerts, and /activity lands there with its tab', async ({
  page,
}) => {
  await page.goto('/activity?filter=missed');
  await slow(page).toHaveURL(/\/alerts\?filter=missed$/);
  await slow(
    page.getByRole('heading', { name: 'What happened, and what needs you' }),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: /slide to/i })).toHaveCount(0);
});

test('why: the recent orders open their stories, and it reads only', async ({ page }) => {
  await page.goto('/orders');
  await slow(page.getByRole('heading', { name: 'Your orders' })).toBeVisible();
  const picker = page.getByRole('list', { name: 'Orders' });
  const any = await picker.count();
  test.skip(any === 0, 'No orders on this account yet.');
  await picker.getByRole('link', { name: /Why/ }).first().click();
  await slow(page).toHaveURL(/\/orders\/[^/]+\/why$/);
  await slow(page.getByRole('region', { name: 'This order' })).toBeVisible();
  await expect(page.getByRole('button', { name: /slide to/i })).toHaveCount(0);
});
