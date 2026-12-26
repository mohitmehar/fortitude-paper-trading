import { expect, test } from '@playwright/test';

import { goldToday, slow } from '../support/live';

/**
 * Rupees first on the ticket and the chart (rule 1), against the real api.
 *
 * The ticket's stop is placed by the engine (Option A: his stop from sign-up
 * on capital x leverage) and drawn in rupees a unit. The browser converts
 * nothing: the review link carries the dollar stop the server sent back.
 *
 * The chart hides its dollar scale until asked, tags the live price in rupees,
 * and on a phone opens its trade sheet collapsed, so the chart is visible.
 */

test('the ticket shows the engine-placed stop in rupees, and hands the card dollars', async ({
  page,
}) => {
  await page.goto('/trade/ticket?instrument=gold');
  const line = page.getByRole('figure', { name: 'Where the stop and target sit' });
  // A tap before hydration, or a cold compile, can lose the first answer.
  await expect(async () => {
    if (!(await line.isVisible())) await page.reload();
    await expect(line).toBeVisible({ timeout: 20_000 });
  }).toPass({ timeout: 60_000 });
  // Gold is a five-figure price a unit: the stop, entry and target are drawn in rupees.
  await expect(line).toContainText(/Stop ₹\d{1,2},\d{2},\d{3}/);
  await expect(line).toContainText(/Entry ₹\d{1,2},\d{2},\d{3}/);

  // The card is handed the server's dollar stop, never a rupee figure.
  const review = page.locator('a[data-kisa="ticket-review"]');
  // At a weekend gold is shut: the figures stand, and Review must stay off.
  const today = await goldToday(page);
  if (today.marketOpen) await slow(review).not.toHaveAttribute('aria-disabled', 'true');
  else await slow(review).toHaveAttribute('aria-disabled', 'true');
  const href = (await review.getAttribute('href')) ?? '';
  const sent = new URLSearchParams(href.split('?')[1] ?? '').get('stop');
  expect(sent).toMatch(/^\d+(\.\d+)?$/);
  const { entry } = today.defaults.buy;
  expect(Number(sent)).toBeLessThan(Number(entry));
});

test('the chart leads with rupees, and on a phone the chart is in view', async ({
  page,
}, testInfo) => {
  await page.goto('/trade/chart/gold');
  const chart = page.getByRole('region', { name: 'Price chart' });
  await slow(page.getByTestId('last-price-rupees')).toContainText('₹');
  await expect(page.getByRole('button', { name: 'Show the $ scale' })).toBeVisible();

  if (testInfo.project.name.includes('phone')) {
    // Collapsed: Buy and Sell on the handle, the card's body hidden.
    const panel = page.getByRole('complementary', { name: 'Trade panel' });
    await expect(panel.getByRole('button', { name: 'Open the trade panel' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    await expect(panel.getByRole('group', { name: 'Pick a side' })).toBeVisible();
    // The top of the chart is above the sheet.
    const chartBox = await chart.boundingBox();
    const panelBox = await panel.boundingBox();
    expect(chartBox).not.toBeNull();
    expect(panelBox).not.toBeNull();
    expect(chartBox!.y + 200).toBeLessThan(panelBox!.y);
  }
});
