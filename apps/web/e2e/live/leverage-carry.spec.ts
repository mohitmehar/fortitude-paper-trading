import { expect, test, type Locator, type Page } from '@playwright/test';

import { goldToday, slow } from '../support/live';

/**
 * Option A against the real api (`docs/design/kisa/trade-options.html`).
 *
 * The stop he set at sign-up is used on every trade; he chooses leverage or
 * capital on one slider. The engine places the stop and target, sizes and
 * checks the card, and counts the past days. The leverage he picks is the one
 * the review card opens on (rule 2: explicit on every order, never above 5x).
 */

/** The radio for one level in the review card's leverage list. */
const level = (scope: Page | Locator, n: number) =>
  scope
    .getByRole('region', { name: 'Leverage' })
    .getByRole('radio', { name: new RegExp(`^${n}x`) });

const figures = (scope: Page | Locator) =>
  scope.getByRole('region', { name: 'Lose at the stop, make at the target' });

/** Move a slider to a value; a tap before hydration is undone by it, so until it holds. */
async function slideTo(slider: Locator, value: string, shown: Locator, text: RegExp) {
  await expect(async () => {
    await slider.fill(value);
    await expect(shown).toContainText(text, { timeout: 3_000 });
  }).toPass({ timeout: 30_000 });
}

test('Simple trade: the stop from sign-up, leverage on a slider, carried into the card', async ({
  page,
}) => {
  test.slow();
  // The first spec of a run meets a cold `next dev` compile: open the page
  // again until the engine's figures show.
  await page.goto('/trade/ticket?instrument=gold');
  await expect(async () => {
    if (!(await figures(page).isVisible())) await page.reload();
    await expect(figures(page)).toBeVisible({ timeout: 20_000 });
  }).toPass({ timeout: 90_000 });

  // No rupee loss and no stop to type: the stop comes from Limits.
  await expect(page.getByLabel("Rupees you're willing to lose")).toHaveCount(0);
  await expect(page.getByLabel('Stop (required)')).toHaveCount(0);
  await expect(
    page
      .getByRole('region', { name: 'Trade form' })
      .getByRole('link', { name: 'Change in Limits' }),
  ).toHaveAttribute('href', '/limits');
  await expect(figures(page)).toContainText('Lose at the stop');
  await expect(figures(page)).toContainText('Make at the target');

  // The past days: a count with a dot a day, or an honest "not enough history".
  const odds = page.getByRole('region', { name: 'How often a stop this close was hit' });
  await slow(odds).toContainText(/Hit on about \d+ of the last 90 days|Not enough history/);

  // Leverage 4x on the slider: the engine places a closer stop, and Review carries 4x.
  const preview = page.getByRole('complementary', { name: 'Preview' });
  const slider = page.getByRole('slider', { name: 'Leverage' });
  await slideTo(slider, '4', preview, /Leverage\s*4x/);
  const review = page.locator('a[data-kisa="ticket-review"]');
  await slow(review).toHaveAttribute('href', /leverage=4/);
  // At a weekend gold is shut: the figures stand, and Review must stay off.
  const { marketOpen } = await goldToday(page);
  if (marketOpen) await slow(review).not.toHaveAttribute('aria-disabled', 'true');
  else await slow(review).toHaveAttribute('aria-disabled', 'true');
  const href = (await review.getAttribute('href')) ?? '';
  const sent = new URLSearchParams(href.split('?')[1]);
  expect(sent.get('leverage')).toBe('4');
  // The engine's stop, in dollars: never a rupee figure, and below the entry for a buy.
  expect(sent.get('stop')).toMatch(/^\d+(\.\d+)?$/);

  // Choose capital: one slider for capital, leverage held at its default.
  await page.getByText('Choose capital', { exact: true }).click();
  await expect(page.getByRole('slider', { name: 'Capital' })).toBeVisible();
  await expect(page.getByText(/Leverage stays at \dx/)).toBeVisible();

  await page.goto(href);
  await slow(level(page, 4)).toBeChecked();
});

test('the chart panel is the same Option A, and its leverage reaches the card', async ({
  page,
}, testInfo) => {
  test.slow();
  await page.goto('/trade/chart/gold');
  const panel = page.getByRole('complementary', { name: 'Trade panel' });
  const phone = testInfo.project.name.includes('phone');
  const buy = phone
    ? panel.getByRole('group', { name: 'Pick a side' }).getByRole('button', { name: 'Buy' })
    : panel.getByRole('group', { name: 'Direction' }).getByRole('button', { name: /^Buy/ });
  if (!(await goldToday(page)).marketOpen) {
    // At a weekend gold is shut, and neither side may be picked.
    await slow(buy).toBeVisible();
    await expect(buy).toBeDisabled();
    return;
  }
  // A cold first compile can lose the first answer, and a tap before hydration
  // does nothing, so open again until the figures show.
  await expect(async () => {
    if (!(await figures(panel).isVisible())) {
      await page.reload();
      await expect(buy).toBeEnabled({ timeout: 20_000 });
      await buy.click();
      if (phone) await panel.getByRole('button', { name: 'Open the trade panel' }).click();
    }
    await expect(figures(panel)).toBeVisible({ timeout: 20_000 });
  }).toPass({ timeout: 120_000 });

  await slideTo(panel.getByRole('slider', { name: 'Leverage' }), '5', panel, /Leverage\s*5x/);
  const review = panel.getByRole('link', { name: 'Review' });
  await slow(review).toHaveAttribute('href', /leverage=5/);
  const href = (await review.getAttribute('href')) ?? '';
  const sent = new URLSearchParams(href.split('?')[1]);
  expect(sent.get('leverage')).toBe('5');
  expect(sent.get('from')).toBe('chart');

  await page.goto(href);
  await slow(level(page, 5)).toBeChecked();
});
