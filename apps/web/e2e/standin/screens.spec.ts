import { expect, test } from '@playwright/test';

/**
 * The screen shells render from fixtures, carry STOP, and fit the phone.
 * Runs on both the desktop and the phone (Pixel 7, 412px) projects.
 */

const ROUTES = [
  ['/home', 'What do you want to try today?'],
  ['/trade/ticket', 'Simple trade'],
  ['/trade/card', 'Trade card'],
  ['/positions', 'Positions'],
  ['/stop', 'Stop'],
] as const;

for (const [path, heading] of ROUTES) {
  test(`${path} renders with STOP in the header and no sideways scroll`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    const stop = page.getByRole('banner').getByRole('link', { name: 'STOP: pause everything' });
    await expect(stop).toBeVisible();
    const box = await stop.boundingBox();
    expect(box?.height).toBeGreaterThanOrEqual(44);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
}

test('the top bar shows the balance, the footer says paper, and no venue is named', async ({
  page,
}) => {
  await page.goto('/home');
  await expect(page.getByRole('banner')).toContainText('Free ₹21,000 of ₹25,000');
  await expect(page.getByRole('contentinfo')).toContainText(
    'Paper · live prices · nothing here is real money',
  );
  expect(await page.locator('body').innerText()).not.toMatch(/delta/i);
});

test('STOP in the header goes to the STOP screen', async ({ page }) => {
  await page.goto('/home');
  await page.getByRole('banner').getByRole('link', { name: 'STOP: pause everything' }).click();
  await expect(page).toHaveURL(/\/stop$/);
});

test('the trade card shows both states, and the slide waits for the amber value', async ({
  page,
}) => {
  await page.goto('/trade/card');
  const collapsed = page.getByRole('region', { name: 'Collapsed' });
  await expect(collapsed.getByRole('button', { name: /Details/ })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  const opened = page.getByRole('region', { name: 'Details open' });
  await expect(opened.getByRole('button', { name: /Details/ })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  await expect(opened.getByText('30 contracts')).toBeVisible();

  const rule = page.getByRole('region', { name: 'AI-filled value' });
  const slide = rule.getByRole('button', { name: /Slide to place/ });
  await expect(slide).toBeDisabled();
  await rule.getByRole('button', { name: /Confirm Why/ }).click();
  await expect(slide).toBeEnabled();
});

test('Simple trade is Option A: the stop from sign-up, then leverage or capital', async ({
  page,
}) => {
  await page.goto('/trade/ticket');
  // The form first, with no chat in front of it; Kisa is one link away.
  await expect(page.getByRole('region', { name: 'Trade form' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Kisa' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Ask Kisa' })).toHaveAttribute('href', '/trade/chat');
  // The stop is never typed here: it is the one set at sign-up, changed in Limits.
  await expect(page.getByLabel('Stop (required)')).toHaveCount(0);
  await expect(page.getByLabel("Rupees you're willing to lose")).toHaveCount(0);
  await expect(
    page
      .getByRole('region', { name: 'Trade form' })
      .getByRole('link', { name: 'Change in Limits' }),
  ).toHaveAttribute('href', '/limits');
  // One toggle, one slider, and the target pills.
  await expect(page.getByText('Choose leverage', { exact: true })).toBeVisible();
  await expect(page.getByText('Choose capital', { exact: true })).toBeVisible();
  await expect(page.getByRole('slider', { name: 'Leverage' })).toBeVisible();
  await expect(page.getByRole('radio', { name: '2× stop' })).toBeChecked();
  // A tap before hydration does nothing on a first `next dev` compile.
  await expect(async () => {
    await page.getByRole('button', { name: /More order types/ }).click();
    await expect(page.getByLabel('Order type')).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
});

test('positions has an Open and a Closed tab', async ({ page }) => {
  await page.goto('/positions');
  await expect(page.getByText('FT-1124-0047', { exact: true })).toBeVisible();
  await page.getByRole('tab', { name: 'Closed' }).click();
  await expect(page.getByText('FT-1024-0031', { exact: false })).toBeVisible();
});
