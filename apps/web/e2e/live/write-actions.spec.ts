import { readFileSync } from 'node:fs';

import { expect, test, type Page } from '@playwright/test';

import { RESET_STATE_FILE, SEED_FILE, type Seed } from '../support/env';
import { slow } from '../support/live';

/**
 * The write actions, against the real api: approve, decline, revoke, paper
 * reset, quiet hours and the habit clear.
 *
 * Two things are asserted for each. When the server says yes, the screen says
 * so in the server's numbers and the change is really there (checked through
 * the api, not the screen). When the server says no, the screen shows the
 * server's own sentence and does **not** show success - and the change is not
 * there.
 */

const seed = (): Seed => JSON.parse(readFileSync(SEED_FILE, 'utf8')) as Seed;

async function adminUsers(page: Page): Promise<{ id: string; email: string; status: string }[]> {
  const response = await page.request.get('/api/v1/admin/users');
  expect(response.status()).toBe(200);
  return ((await response.json()) as { users: { id: string; email: string; status: string }[] })
    .users;
}

async function requests(page: Page): Promise<{ id: string; email: string; status: string }[]> {
  const response = await page.request.get('/api/v1/admin/access-requests');
  expect(response.status()).toBe(200);
  return ((await response.json()) as { requests: { id: string; email: string; status: string }[] })
    .requests;
}

// The admin screen is one page (the Kisa design has no tabs): the access
// section is on it, so wait for its heading rather than for a tab to click.
async function openApprovals(page: Page) {
  await page.goto('/admin');
  await slow(page.getByRole('heading', { name: /^Waitlist/ })).toBeVisible();
}

// Each spec file runs on a desktop and a phone project; the seeded rows are
// single-use, so the destructive ones run on desktop only.

test.describe('admin', () => {
  test.skip(({ isMobile }) => isMobile, 'single-use seeded rows: desktop only');

  test('approve: nothing says approved until the server does, then the request is gone', async ({
    page,
  }) => {
    const { approveEmail } = seed();
    test.skip(
      approveEmail === '',
      'The api limit on access requests is spent and none are waiting.',
    );
    await openApprovals(page);
    const row = page.getByRole('listitem').filter({ hasText: approveEmail });
    await slow(row).toBeVisible();

    // The server refuses (the invite email could not go): the screen says so
    // and does not say "Approved".
    await page.route('**/api/v1/admin/access-requests/*/approve', (route) =>
      route.fulfill({ status: 503, json: { detail: 'The invite could not be sent right now.' } }),
    );
    await row.getByRole('button', { name: 'Let them in' }).click();
    await slow(row.getByRole('alert')).toContainText('The invite could not be sent right now.');
    await expect(row).not.toContainText('Approved');
    await page.unroute('**/api/v1/admin/access-requests/*/approve');
    // And nothing was changed on the server.
    const stillPending = (await requests(page)).find((r) => r.email === approveEmail);
    expect(stillPending?.status).toBe('pending');

    // Now for real.
    await row.getByRole('button', { name: 'Let them in' }).click();
    await slow(row.getByRole('status')).toContainText('Approved. The invite has been emailed.');
    const after = (await requests(page)).find((r) => r.email === approveEmail);
    expect(after?.status).toBe('approved');
  });

  test('decline: shown only after the server confirms, and it sticks', async ({ page }) => {
    const { declineEmail } = seed();
    test.skip(
      declineEmail === '',
      'The api limit on access requests is spent and none are waiting.',
    );
    await openApprovals(page);
    const row = page.getByRole('listitem').filter({ hasText: declineEmail });
    await slow(row).toBeVisible();
    await row.getByRole('button', { name: 'Decline' }).click();
    await slow(row.getByRole('status')).toContainText('Declined');
    const after = (await requests(page)).find((r) => r.email === declineEmail);
    expect(after?.status).toBe('declined');
  });

  test('revoke: asks twice, refuses honestly, then ends access for real', async ({ page }) => {
    const { revokeEmail } = seed();
    await openApprovals(page);
    const row = page.getByRole('listitem').filter({ hasText: revokeEmail });
    await slow(row).toBeVisible();

    await row.getByRole('button', { name: 'Revoke' }).click();
    // The first tap only asks. Nothing has happened.
    expect((await adminUsers(page)).find((u) => u.email === revokeEmail)?.status).toBe('active');

    await page.route('**/api/v1/admin/users/*/revoke', (route) =>
      route.fulfill({ status: 500, json: { detail: 'Something went wrong on our side.' } }),
    );
    await row.getByRole('button', { name: /Confirm: revoke/ }).click();
    await slow(row.getByRole('alert')).toContainText('Something went wrong on our side.');
    await expect(row).not.toContainText('Revoked');
    await page.unroute('**/api/v1/admin/users/*/revoke');
    expect((await adminUsers(page)).find((u) => u.email === revokeEmail)?.status).toBe('active');

    await row.getByRole('button', { name: 'Revoke' }).click();
    await row.getByRole('button', { name: /Confirm: revoke/ }).click();
    await slow(row.getByRole('status')).toContainText('Revoked.');
    expect((await adminUsers(page)).find((u) => u.email === revokeEmail)?.status).toBe('revoked');
  });
});

test.describe('settings', () => {
  test('quiet hours: a refusal is shown as the server wrote it and the pickers go back', async ({
    page,
  }) => {
    await page.goto('/settings');
    const from = page.locator('#quiet-from');
    const to = page.locator('#quiet-to');
    await slow(from).toBeVisible();
    const before = await from.inputValue();

    await page.route('**/api/v1/me/quiet-hours', (route) =>
      route.fulfill({ status: 422, json: { detail: 'Pick times on the hour or half hour.' } }),
    );
    await from.selectOption(before === '21:00' ? '20:30' : '21:00');
    await slow(page.getByRole('alert').filter({ hasText: 'Not saved.' })).toContainText(
      'Not saved. Pick times on the hour',
    );
    await expect(page.getByText(/Saved:/)).toHaveCount(0);
    await expect(from).toHaveValue(before);
    await page.unroute('**/api/v1/me/quiet-hours');
    expect(await to.inputValue()).toBeTruthy();
  });

  test('quiet hours: saved means the server stored it, and it survives a reload', async ({
    page,
  }) => {
    await page.goto('/settings');
    const from = page.locator('#quiet-from');
    await slow(from).toBeVisible();
    const target = (await from.inputValue()) === '22:30' ? '22:00' : '22:30';
    await from.selectOption(target);
    await slow(page.getByRole('status').filter({ hasText: 'Saved: quiet from' })).toContainText(
      target,
    );

    // The api itself holds it.
    const settings = await page.request.get('/api/v1/me/settings');
    expect(settings.status()).toBe(200);
    expect(JSON.stringify(await settings.json())).toContain(target);

    await page.reload();
    await expect(page.locator('#quiet-from')).toHaveValue(target);
  });

  // A reset closes every open trade, so it runs as a trader nobody else trades
  // as (RESET_STATE_FILE in support/env.ts) - never the one place-order uses.
  test.describe('as its own trader', () => {
    test.use({ storageState: RESET_STATE_FILE });

    test('paper reset: shows the server’s figure first, changes nothing until confirmed', async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile, 'one reset per run is plenty');
      await page.goto('/settings');
      // The design's "start again": pick an amount, see what it does, then slide.
      const ask = page.getByRole('button', { name: /See what starting again with/ });
      await slow(ask).toBeVisible();
      const before = await (await page.request.get('/api/v1/paper-account')).json();

      await ask.click();
      const confirmGroup = page.getByRole('group', { name: 'Confirm starting again' });
      await slow(confirmGroup).toBeVisible();
      await expect(confirmGroup).toContainText('Your balance goes back to');
      await expect(confirmGroup).toContainText('₹');
      // Asking changed nothing.
      const asked = await (await page.request.get('/api/v1/paper-account')).json();
      expect(asked.reset_count).toBe(before.reset_count);

      // Open trades need the box ticked before the slide is enabled.
      const understood = confirmGroup.getByRole('checkbox', { name: /I understand/ });
      if ((await understood.count()) > 0) await understood.check();
      // The slide is a button: keyboard activation (Enter) confirms it, as a drag does.
      const slide = confirmGroup.getByRole('button', { name: /Slide to start again/ });
      await expect(slide).toBeEnabled();

      // The server refuses the confirm: not done, and the sentence is its own.
      await page.route('**/api/v1/paper-account/reset', async (route) => {
        const body = route.request().postDataJSON() as { confirm?: boolean };
        if (body.confirm) {
          await route.fulfill({
            status: 409,
            json: { detail: 'Resets are paused right now. Try again shortly.' },
          });
        } else {
          await route.continue();
        }
      });
      await slide.focus();
      await page.keyboard.press('Enter');
      await slow(confirmGroup.getByRole('alert')).toContainText('Resets are paused right now');
      await expect(page.getByText(/You.re starting again with/)).toHaveCount(0);
      await page.unroute('**/api/v1/paper-account/reset');
      expect((await (await page.request.get('/api/v1/paper-account')).json()).reset_count).toBe(
        before.reset_count,
      );

      // Now for real: done is the server's numbers.
      await slow(slide).toBeEnabled();
      await slide.focus();
      await page.keyboard.press('Enter');
      await slow(page.getByRole('status').filter({ hasText: /starting again with/ })).toBeVisible();
      const after = await (await page.request.get('/api/v1/paper-account')).json();
      expect(after.reset_count).toBe(before.reset_count + 1);
      expect(after.starting_paise).toBe(before.starting_paise);
    });
  });

  test('habit clear: says what the server said, and says nothing when it refuses', async ({
    page,
  }) => {
    await page.goto('/settings');
    const clear = page.getByRole('button', { name: 'Clear my habit profile' });
    await slow(clear).toBeVisible();

    await page.route('**/api/v1/habit-profile/clear', (route) =>
      route.fulfill({ status: 500, json: { detail: 'Something went wrong on our side.' } }),
    );
    await clear.click();
    await slow(page.getByRole('alert').filter({ hasText: 'Not cleared.' })).toContainText(
      'Something went wrong on our side.',
    );
    await expect(page.getByText(/^Cleared./)).toHaveCount(0);
    await page.unroute('**/api/v1/habit-profile/clear');

    await clear.click();
    const done = page.getByRole('status').filter({ hasText: /Cleared|nothing to clear/i });
    await slow(done).toBeVisible();
    expect(await page.locator('body').innerText()).not.toMatch(/delta/i);
  });
});
