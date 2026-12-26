import { expect, test } from '@playwright/test';

import { engineCard, goldCard, goldToday, rupeesUp, slow } from '../support/live';

/**
 * Margin mode on the trade card, against the real engine: isolated by default,
 * cross on request, and the card says what actually differs.
 *
 * The card is built by the api's card builder from today's live price, so these
 * assert behaviour that does not depend on a particular price: the toggle is
 * there, isolated is chosen, choosing cross rebuilds the card with the SAME
 * rupees at risk, the words on screen are the honest ones - and the rupees on
 * screen are the engine's own.
 */

test('isolated is chosen by default and cross is one tap away', async ({ page }) => {
  await page.goto(await goldCard(page));
  const group = page.getByRole('group', { name: 'Margin mode' });
  await slow(group).toBeVisible();

  const isolated = group.getByRole('radio', { name: /Isolated/ });
  const cross = group.getByRole('radio', { name: /Cross/ });
  await expect(isolated).toBeChecked();
  await expect(cross).not.toBeChecked();
  await expect(group.getByRole('radio')).toHaveCount(2);
});

test('it says what stays the same and what moves, in plain words', async ({ page }) => {
  await page.goto(await goldCard(page));
  const group = page.getByRole('group', { name: 'Margin mode' });
  await slow(group).toBeVisible();

  await expect(group).toContainText('the same either way');
  await expect(group).toContainText('Only the forced close moves');
  await expect(group).toContainText('looks safer');
  await expect(group).toContainText('costs your account, not just this trade');
  // Rupees first: what a forced close could take is a rupee figure.
  await expect(group).toContainText('could take up to');
  await expect(group).toContainText('₹');

  const text = await page.locator('body').innerText();
  expect(text).not.toMatch(/delta/i);
  expect(text).not.toMatch(/liquidat/i);
});

test('the rupees on the card are the engine’s own', async ({ page }) => {
  const today = await goldToday(page);
  await page.goto(await goldCard(page));
  const card = page.getByRole('article', { name: /Trade card/ });
  await slow(card.locator('div.bg-risk-band')).toBeVisible();

  // Ask the engine the same question, bypassing every screen.
  const engine = await engineCard(page, {
    symbol: 'XAUTUSD',
    side: 'long',
    stop: today.defaults.buy.stop,
    risk_paise: 50000,
    leverage: 3,
    margin_mode: 'isolated',
  });
  expect(engine.max_loss_paise).toBeGreaterThan(0);
  expect(engine.max_loss_paise).toBeLessThanOrEqual(50000);
  // At a weekend gold is shut, and the card says so in place of the figure.
  await expect(card.locator('div.bg-risk-band')).toContainText(
    today.marketOpen
      ? rupeesUp(engine.max_loss_paise)
      : 'Gold is shut for new trades while its market is closed',
  );
});

test('choosing cross rebuilds the card and leaves the rupees at risk alone', async ({ page }) => {
  await page.goto(await goldCard(page));
  const group = page.getByRole('group', { name: 'Margin mode' });
  await slow(group).toBeVisible();

  const card = page.getByRole('article', { name: /Trade card/ });
  const mostYouCanLose = card.locator('div.bg-risk-band');
  const before = await mostYouCanLose.innerText();
  const safetyBefore = await card.getByText(/A forced close would hit/).innerText();

  await group.getByRole('radio', { name: /Cross/ }).check();
  await slow(group.getByRole('radio', { name: /Cross/ })).toBeChecked();
  await slow(group).toHaveAttribute('aria-busy', 'false');
  await slow(group).toHaveAttribute('data-margin-mode', 'cross');

  // The stop, the rupees at risk and what it could make are the same.
  expect(await mostYouCanLose.innerText()).toBe(before);
  // The forced close is the one thing that moved.
  const safetyAfter = await card.getByText(/A forced close would hit/).innerText();
  expect(safetyAfter).not.toBe(safetyBefore);

  // And back: isolated again gives exactly the first card.
  await group.getByRole('radio', { name: /Isolated/ }).check();
  await slow(group).toHaveAttribute('data-margin-mode', 'isolated');
  await slow(card.getByText(/A forced close would hit/)).toHaveText(safetyBefore);
});

test('there is no slide while the card is rebuilding for a new choice', async ({ page }) => {
  const today = await goldToday(page);
  test.skip(!today.marketOpen, 'Gold is shut, so the card is blocked and there is no slide.');
  await page.goto(await goldCard(page));
  const group = page.getByRole('group', { name: 'Margin mode' });
  await slow(group).toBeVisible();
  await slow(page.getByText(/Slide to place/)).toBeVisible();

  // Hold the rebuild so the in-between state can be seen.
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route('**/api/v1/cards/preview', async (route) => {
    await held;
    await route.continue();
  });
  await group.getByRole('radio', { name: /Cross/ }).check();
  await expect(page.getByText('Updating your card')).toBeVisible();
  await expect(page.getByText(/Slide to place/)).toHaveCount(0);
  release();
  await slow(page.getByText(/Slide to place/)).toBeVisible();
});

test('cross survives a reload through the address', async ({ page }) => {
  await page.goto(await goldCard(page, '&margin_mode=cross'));
  const group = page.getByRole('group', { name: 'Margin mode' });
  await slow(group).toBeVisible();
  await expect(group.getByRole('radio', { name: /Cross/ })).toBeChecked();
});

test('an api that fails shows no card and no number, only that it could not be priced', async ({
  page,
}) => {
  await page.route('**/api/v1/cards/preview', (route) =>
    route.fulfill({ status: 502, json: { detail: 'The service could not be reached.' } }),
  );
  await page.goto(await goldCard(page));
  // The screen says what the server said (or, with no sentence, that it could not be priced).
  await slow(
    page.getByText(/The service could not be reached.|This card could not be priced/),
  ).toBeVisible();
  await expect(page.getByRole('article', { name: /Trade card/ })).toHaveCount(0);
  await expect(page.getByText(/Slide to place/)).toHaveCount(0);
});
