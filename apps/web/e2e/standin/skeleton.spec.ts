import { expect, test } from '@playwright/test';

/**
 * The app builds, serves and routes its root. In the stand-in build there is
 * no sign-in, so `/` goes straight to home.
 */

test('the root route goes to home in the stand-in build', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveURL(/\/home$/);
});
