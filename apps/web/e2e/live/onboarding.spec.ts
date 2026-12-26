import { expect, test } from '@playwright/test';

import { slow } from '../support/live';
import { codesFromFile, createUser } from '../support/session';

/**
 * S01-S05 in the browser: a signed-out visitor is sent to sign-in, gets an
 * emailed code, reads the notice and the terms, answers "How do you decide?",
 * keeps the starting amount, sees his paper account in rupees, skips the
 * phone step, and lands on home.
 *
 * The trader is made by the api's own `create-admin` command (an approved
 * person, as an invite would make him), and the code is read from the mail
 * sink the global setup runs. No network: the harness is hermetic.
 */

// Signed out: none of the setup's session.
test.use({ storageState: { cookies: [], origins: [] } });

async function waitForCode(email: string, before: number): Promise<string> {
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    const codes = codesFromFile(email);
    if (codes.length > before) return codes[codes.length - 1];
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`no sign-in code arrived for ${email}`);
}

test('a signed-out visit to a signed-in screen goes to sign-in', async ({ page }) => {
  await page.goto('/positions');
  await expect(page).toHaveURL(/\/access\?next=%2Fpositions$/);
  await page.goto('/');
  await expect(page).toHaveURL(/\/access$/);
  await slow(page.getByRole('heading', { name: 'Hi, I’m Kisa' })).toBeVisible();
  // The two doors, and the way back in for someone who has been here before.
  await slow(page.getByRole('button', { name: 'I have an invite' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Join the waitlist' })).toBeVisible();
  // Rule 9: the venue is never named on screen.
  await expect(page.locator('body')).not.toContainText(/delta/i);
});

test('joining the waitlist: email, age and purpose, one question at a time', async ({ page }) => {
  let sent: Record<string, unknown> = {};
  // Answered here, because the api allows three requests an hour from one address and the setup uses them.
  await page.route('**/api/v1/access-requests', async (route) => {
    sent = route.request().postDataJSON() as Record<string, unknown>;
    await route.fulfill({
      status: 202,
      json: { message: 'We have your request.', approved: false },
    });
  });
  await page.goto('/');
  await slow(page.getByRole('button', { name: 'Join the waitlist' })).toBeVisible();
  await page.getByRole('button', { name: 'Join the waitlist' }).click();
  const bar = page.getByRole('progressbar', { name: 'Setup progress' });
  await page.getByLabel('Your email').fill('asha@fortitude.test');
  await expect(page.getByText('2/6')).toBeVisible();
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByLabel('Your age').fill('29');
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByRole('button', { name: /Active trader/ }).click();
  await page.getByLabel('Your name').fill('Asha Rao');
  await page.getByLabel('Mobile number').fill('98765 43210');
  await expect(page.getByText('5/6')).toBeVisible();
  await page.getByRole('button', { name: 'Join the waitlist' }).click();
  await expect(page.getByText(/You’re on the waitlist/)).toBeVisible();
  // Joining is the end of it: a bar left part-way reads as more steps to come.
  await expect(bar).toHaveAttribute('aria-valuenow', '6');
  await expect(page.getByText('Done', { exact: true })).toBeVisible();
  expect(sent).toMatchObject({
    email: 'asha@fortitude.test',
    name: 'Asha Rao',
    note: 'Age 29 · Active trader',
  });
});

test('the last waitlist step takes an autofilled number, and shows why it was refused', async ({
  page,
}) => {
  const sent: string[] = [];
  const refusal = /That mobile number is already used with another account/;
  await page.route('**/api/v1/access-requests', async (route) => {
    sent.push((route.request().postDataJSON() as { mobile: string }).mobile);
    await route.fulfill({
      status: 409,
      json: { error: { code: 'contact_in_use', message: 'In use.' }, detail: 'In use.' },
    });
  });
  await page.goto('/');
  await slow(page.getByRole('button', { name: 'Join the waitlist' })).toBeVisible();
  await page.getByRole('button', { name: 'Join the waitlist' }).click();
  await page.getByLabel('Your email').fill('asha@fortitude.test');
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByLabel('Your age').fill('29');
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByRole('button', { name: /Active trader/ }).click();
  await page.getByLabel('Your name').fill('Asha Rao');
  const mobile = page.getByLabel('Mobile number');
  const join = page.getByRole('button', { name: 'Join the waitlist' });

  // Too short: he is told what is wrong, and nothing is sent.
  await mobile.fill('98765');
  await join.click();
  await expect(page.getByText(/10-digit Indian mobile number/)).toBeInViewport();
  expect(sent).toEqual([]);

  // The shapes a phone's autofill gives, with the country code or a leading 0.
  for (const typed of ['098765 43210', '+91 98765 43210', '98765 43210']) {
    await mobile.fill(typed);
    await join.click();
    const told = page.getByText(refusal);
    await expect(told).toBeVisible();
    // On screen, and clear of the "Ask me something" bar fixed to the bottom.
    await expect
      .poll(async () => {
        const line = await told.boundingBox();
        const bar = await page.getByLabel('Ask Kisa').boundingBox();
        return line !== null && bar !== null && line.y >= 0 && line.y + line.height <= bar.y;
      })
      .toBe(true);
  }
  expect(sent).toEqual(['9876543210', '9876543210', '9876543210']);
});

test('a new trader signs in with an emailed code and reaches home', async ({ page }, info) => {
  // Nine steps, each a first compile under `next dev`: more than one default budget.
  test.setTimeout(180_000);
  const email = `onboard-${Date.now().toString(36)}-${info.project.name}@fortitude.test`;
  createUser(email, 'Onboarding Trader');

  await page.goto('/');
  await slow(page.getByRole('button', { name: 'Sign in' })).toBeVisible();
  await page.getByRole('button', { name: 'Sign in' }).click();
  await slow(page.getByLabel('Your email')).toBeVisible();
  // Codes go by email only; mobile is shown as coming later and cannot be picked.
  await expect(page.getByRole('radio', { name: /Mobile/ })).toBeDisabled();
  const before = codesFromFile(email).length;
  await page.getByLabel('Your email').fill(email);
  await page.getByRole('button', { name: 'Send my code' }).click();

  const code = await waitForCode(email, before);
  await slow(page.getByLabel('Your code')).toBeVisible();
  await page.getByLabel('Your code').fill(code);
  await page.getByRole('button', { name: 'Continue' }).click();

  // S02: the notice, as the api words it.
  await slow(page.getByText('No real money is used.').first()).toBeVisible();
  await page.getByRole('button', { name: 'Got it' }).click();

  // S03: the terms the api returns; agreeing needs the tick.
  const agree = page.getByRole('button', { name: 'I agree' });
  await slow(agree).toBeDisabled();
  await page.getByLabel('I have read and accept these terms').check();
  await agree.click();

  // S04: five answers and the reassurance, from the api.
  await slow(page.getByText("Don't worry, you can change this later.")).toBeVisible();
  await expect(
    page.getByRole('radiogroup', { name: 'How you decide' }).getByRole('radio'),
  ).toHaveCount(5);
  await page.getByRole('radio', { name: /^Charts/ }).click();
  await page.getByRole('button', { name: 'Use charts' }).click();

  // S05: paper money, in rupees first; the api's default is kept.
  const start = page.getByRole('button', { name: 'Start with ₹25,000' });
  await slow(start).toBeVisible();
  await start.click();
  await slow(page.getByRole('heading', { name: /₹25,000 to practise with/ })).toBeVisible();

  // The phone step is optional.
  await slow(page.getByRole('button', { name: 'Skip for now' })).toBeVisible();
  await page.getByRole('button', { name: 'Skip for now' }).click();
  await slow(page.getByRole('button', { name: 'Go to my home first' })).toBeVisible();
  await page.getByRole('button', { name: 'Go to my home first' }).click();
  await slow(page).toHaveURL(/\/home$/);

  // Signed in and onboarded: `/` and `/access` both go home now.
  await page.goto('/');
  await slow(page).toHaveURL(/\/home$/);
  await page.goto('/access');
  await slow(page).toHaveURL(/\/home$/);
});
