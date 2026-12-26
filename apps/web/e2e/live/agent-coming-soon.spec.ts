import { expect, test } from '@playwright/test';

import { slow } from '../support/live';

/**
 * The event agent proposes nothing until its risk gate is connected, so no
 * screen may offer to switch it on (`lib/agent-open.ts`). When that flag turns
 * true, this spec goes with it.
 */

test('the event agent says Coming soon and offers no switch', async ({ page }) => {
  await page.goto('/agent');
  await slow(page.getByRole('heading', { name: 'You can’t switch it on yet' })).toBeVisible();
  await expect(page.getByText('Coming soon', { exact: true }).first()).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Switch it on' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: /slide to sign|switch it on/i })).toHaveCount(0);
  await page.getByRole('main').getByRole('link', { name: 'Browse strategies' }).click();
  await expect(page).toHaveURL(/\/strategies$/, { timeout: 30_000 });
});

test('Automate marks the event agent Coming soon', async ({ page }) => {
  await page.goto('/automate');
  const agent = page.getByRole('region', { name: 'Event agent' });
  await slow(agent.getByText('Coming soon', { exact: true })).toBeVisible();
  await expect(agent.getByText('Not switched on.')).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Two ways in, one way out' })).toBeVisible();
});
