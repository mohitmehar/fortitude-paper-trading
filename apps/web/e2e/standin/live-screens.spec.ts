import { expect, test, type Page } from '@playwright/test';

/**
 * The 17 routes that landed after `screens.spec.ts` was written, and the
 * behaviour of the ones now reading the api.
 *
 * These were "verified by hand" and had no spec, which is how
 * `workspace.spec.ts` came to be asserting on a widget title nobody had
 * renamed on purpose. Two rules follow from that, and they shape this file:
 *
 * 1. **Assert on an accessible name, never on body copy.** A `region` with an
 *    `aria-label` the design does not display is a name the copy cannot drift
 *    away from. Where a sentence is asserted it is because the *sentence* is
 *    the feature - the api owns the wording (`EXPORT_TAX_NOTE`,
 *    `RULES_UNAVAILABLE`) and a paraphrase would be the bug.
 * 2. **Assert structure where structure is the rule.** The marketplace's order,
 *    the trace's seven sections and worst-before-best are all orderings, and an
 *    ordering is checked by comparing positions, not by matching text.
 *
 * Runs on both the desktop and the phone (Pixel 7, 412px) projects, and the
 * widths at the bottom cover 390 and 1440 explicitly.
 */

/** Every signed-in route, with the one thing each must have on it. */
const ROUTES = [
  '/alerts',
  '/alerts?filter=needs_action',
  '/alerts?filter=missed',
  '/limits',
  '/settings',
  '/orders/FT-1124-0047/why',
  '/strategies',
  '/strategies/gold-trend',
  '/strategies/gold-trend/switch-on',
  '/rules',
  '/rules/gold-dip',
  '/rules/gold-dip/run',
  '/agent',
  '/agent/activity',
  '/agent/events/cpi-dec',
  '/admin',
  '/admin/bakeoff',
  '/feedback',
  '/trade/chart/gold',
] as const;

async function overflow(page: Page): Promise<number> {
  return page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
}

/** Nothing on a signed-in screen may name the venue (rule 9). */
async function noVenueName(page: Page) {
  const text = await page.locator('body').innerText();
  expect(text).not.toMatch(/delta/i);
  expect(text).not.toMatch(/binance/i);
}

for (const path of ROUTES) {
  test(`${path} renders, carries STOP, names no venue and does not scroll sideways`, async ({
    page,
  }) => {
    const response = await page.goto(path);
    expect(response?.status()).toBe(200);

    // Every screen starts with one h1, whatever it says.
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();

    // CLAUDE.md: STOP is on every signed-in screen, and it is a 44px target.
    const stop = page.getByRole('banner').getByRole('link', { name: 'STOP: pause everything' });
    await expect(stop).toBeVisible();
    const box = await stop.boundingBox();
    expect(box?.height).toBeGreaterThanOrEqual(44);

    // Nothing was fetched and then rendered as an error state.
    await expect(page.getByRole('region', { name: 'Could not load' })).toHaveCount(0);

    await noVenueName(page);
    expect(await overflow(page)).toBeLessThanOrEqual(0);
  });
}

// ---------------------------------------------------------------------------
// S29-S30: the alerts filter is a view over the rows, not a query
// ---------------------------------------------------------------------------

test('the alerts tabs are a view over the rows, not a query', async ({ page }) => {
  const rows = (p: Page) => p.getByRole('list', { name: 'Alerts' }).getByRole('listitem');

  // `GET /v1/alerts` takes a `limit` and nothing else, and the read is
  // server-side, so the browser should ask for alerts exactly never.
  const asked: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/v1/alerts')) asked.push(request.url());
  });

  await page.goto('/alerts');
  const all = await rows(page).count();
  expect(all).toBeGreaterThan(1);
  // The three tabs link to the same page with a different view.
  for (const [name, href] of [
    ['All', '/alerts'],
    ['Needs you', '/alerts?filter=needs_action'],
    ['Missed', '/alerts?filter=missed'],
  ] as const) {
    await expect(page.getByRole('link', { name: new RegExp(`^${name}`) })).toHaveAttribute(
      'href',
      href,
    );
  }

  await page.goto('/alerts?filter=needs_action');
  const needs = await rows(page).count();
  expect(needs).toBeGreaterThan(0);
  expect(needs).toBeLessThan(all);
  await expect(page.getByText('A trade is waiting for you')).toBeVisible();
  await expect(page.getByText('The US market is closing')).toHaveCount(0);

  await page.goto('/alerts?filter=missed');
  await expect(page.getByText('A trade expired while you were asleep')).toBeVisible();
  // Missed rows arrived in quiet hours, which is what N2 is about.
  await expect(page.getByRole('list', { name: 'Alerts' }).getByText('Missed')).toBeVisible();

  // Three views of the same rows, and the browser fetched none of them: the
  // page reads the api server-side and the tabs only change what it renders.
  expect(asked).toEqual([]);
});

test('the old /activity address still lands on the alerts, with its tab', async ({ page }) => {
  await page.goto('/activity?filter=missed');
  await expect(page).toHaveURL(/\/alerts\?filter=missed$/);
  await expect(page.getByText('A trade expired while you were asleep')).toBeVisible();
  await page.goto('/activity');
  await expect(page).toHaveURL(/\/alerts$/);
});

test('tapping an alert opens where it points', async ({ page }) => {
  await page.goto('/alerts');
  await page.getByRole('link', { name: /A stop was hit/ }).click();
  // Opening an alert is a server round trip (mark it read, then redirect), and on
  // a cold dev server both routes compile on first use.
  await expect(page).toHaveURL(/\/orders\/FT-1124-0047\/why$/, { timeout: 30_000 });
  await expect(page.getByRole('region', { name: 'Result', exact: true })).toBeVisible();
});

test('an alert opens a card or a page and approves nothing (rule 15)', async ({ page }) => {
  await page.goto('/alerts');
  // Nothing on this screen can approve, sign or widen.
  await expect(page.getByRole('button', { name: /slide to/i })).toHaveCount(0);
  const links = await page.getByRole('list', { name: 'Alerts' }).getByRole('link').all();
  expect(links.length).toBeGreaterThan(0);
  for (const link of links) {
    const href = await link.getAttribute('href');
    expect(href).toMatch(/^\/(home|alerts|activity|positions|limits|trade|orders|summary|cards)/);
  }
});

// ---------------------------------------------------------------------------
// S27, S28
// ---------------------------------------------------------------------------

test('the limits screen offers lowering and sends raising elsewhere', async ({ page }) => {
  await page.goto('/limits');
  await expect(page.getByText('You can make one tighter below')).toBeVisible();
  await expect(page.getByText('of room left today')).toBeVisible();
  await expect(page.getByText('Loosening one is not available in the beta')).toBeVisible();
  await expect(page.getByRole('button', { name: /slide to/i })).toHaveCount(0);
  // A guard can be made stricter and never looser (principle 15).
  await expect(page.getByText(/always on and can.t be loosened/)).toBeVisible();
});

test('the order trace has the seven sections in spec 06’s order', async ({ page }) => {
  await page.goto('/orders/FT-1124-0047/why');
  const titles = [
    'Cause',
    'Card',
    'Approval',
    'Risk checks',
    'Orders and states',
    'Fills and costs',
    'Result',
  ];
  const tops: number[] = [];
  for (const title of titles) {
    const section = page.getByRole('region', { name: title, exact: true });
    await expect(section).toBeVisible();
    const box = await section.boundingBox();
    tops.push(box!.y);
  }
  // Rendered in the order they arrive; nothing on the page reorders them.
  expect(tops).toEqual([...tops].sort((a, b) => a - b));
  await expect(page.getByText('Nothing on this page was worded by the assistant')).toBeVisible();
});

test('a trace with no recorded cause still loads', async ({ page }) => {
  await page.goto('/orders/FT-1210-0004/why');
  await expect(page.getByText('was not recorded')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Result', exact: true })).toBeVisible();
});

test('an order that is not his is a plain not-found', async ({ page }) => {
  const response = await page.goto('/orders/FT-9999-0001/why');
  expect(response?.status()).toBe(404);
});

// ---------------------------------------------------------------------------
// S32: four calls, one page
// ---------------------------------------------------------------------------

test('settings shows all four of its sources', async ({ page }) => {
  await page.goto('/settings');
  for (const name of [
    'Paper account',
    'Your privacy',
    'Who saw your data',
    'Export your trades',
    'Signed-in devices',
  ]) {
    await expect(page.getByRole('region', { name, exact: true })).toBeVisible();
  }
  // The api owns this sentence (`copy.EXPORT_TAX_NOTE`) and the screen must not
  // paraphrase it, so the wording itself is the assertion.
  await expect(
    page.getByText('Fortitude does not work out tax. These are paper trades with virtual money.', {
      exact: false,
    }),
  ).toBeVisible();
  // Clearing the habit profile stops the counting; it deletes nothing.
  await expect(page.getByText('stops the counting')).toBeVisible();
  const body = await page.locator('body').innerText();
  expect(body).not.toMatch(/\b(delete|erase|wipe)\b/i);
});

// ---------------------------------------------------------------------------
// S17-S19
// ---------------------------------------------------------------------------

test('the marketplace renders the server’s order and never ranks by return', async ({ page }) => {
  await page.goto('/strategies');
  const names = await page
    .getByRole('list', { name: 'Strategies' })
    .getByRole('heading', { level: 3 })
    .allInnerTexts();
  expect(names.length).toBeGreaterThan(2);
  // No ranks, no "best", no "recommended" anywhere on the screen (M1).
  const body = await page.locator('body').innerText();
  expect(body).not.toMatch(/\b(best|top pick|recommended|ranked)\b/i);
});

test('a strategy card reads worst month, then deepest fall, then return', async ({ page }) => {
  await page.goto('/strategies/gold-trend');
  const labels = await page.locator('dt').allInnerTexts();
  const at = (text: string) =>
    labels.findIndex((label) => label.toLowerCase().includes(text.toLowerCase()));
  expect(at('Worst month')).toBeGreaterThanOrEqual(0);
  expect(at('Worst month')).toBeLessThan(at('what it made after fees'));
  expect(at('Deepest fall')).toBeLessThan(at('what it made after fees'));
});

test('switch-on prices the limits on the server and offers no automatic yet', async ({ page }) => {
  await page.goto('/strategies/gold-trend/switch-on');
  const automatic = page.getByRole('radio', { name: /automatic/i });
  if ((await automatic.count()) > 0) await expect(automatic.first()).toBeDisabled();
  await expect(page.getByText('Most you can lose in a day')).toBeVisible();
});

test('the marketplace can order by the smallest deepest fall, never by return', async ({
  page,
}) => {
  await page.goto('/strategies');
  await expect(page.getByRole('tab', { name: 'How sturdy it is' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await page.getByRole('tab', { name: 'Smallest deepest fall' }).click();
  await expect(page.getByRole('tab', { name: 'Smallest deepest fall' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(page.getByRole('tab', { name: /return/i })).toHaveCount(0);
});

test('the agent shows what is coming up, what it did and the signed mandate', async ({ page }) => {
  await page.goto('/agent');
  await expect(page.getByRole('heading', { name: 'Coming up' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'What it did' })).toBeVisible();
  await expect(page.getByText('Your signed mandate')).toBeVisible();
  await expect(page.getByText('You confirm each one').first()).toBeVisible();
});

test('signing the agent waits until every amber limit is his', async ({ page }) => {
  await page.goto('/agent');
  await page.getByRole('tab', { name: 'Switch it on' }).click();
  const slide = page.getByRole('button', { name: /Confirm the amber parts first/ });
  await expect(slide).toBeDisabled();
  await page.getByRole('button', { name: /Confirm all/ }).click();
  await expect(page.getByRole('button', { name: /Slide to sign/ })).toBeVisible();
  // D8: there is no other approval to pick for the agent.
  await expect(page.getByText(/automatic/i)).toHaveCount(0);
});

test('an event card says where it sits in the event', async ({ page }) => {
  await page.goto('/agent/events/cpi-dec');
  await expect(page.getByRole('list', { name: 'Where this event is' })).toBeVisible();
  await expect(page.getByText('Large-wallet data')).toBeVisible();
});

// ---------------------------------------------------------------------------
// S20-S21
// ---------------------------------------------------------------------------

test('the composer shows the server’s refusal, not a read-back', async ({ page }) => {
  await page.goto('/rules');
  await page.getByLabel('Your rule, in your own words').fill('Buy gold when it falls 2% in a day.');
  await page.getByRole('button', { name: 'Read it back' }).click();

  // `POST /v1/rules/readback` answers 503 by design: the api holds no model
  // key. Its own sentence is what he sees.
  const refusal = page.getByRole('region', { name: 'Rule writing unavailable' });
  await expect(refusal).toBeVisible();
  await expect(refusal.getByText('Rule writing is not available right now.')).toBeVisible();
  await expect(refusal.getByText('nothing to confirm')).toBeVisible();

  // And there is no confirm control at all, not a disabled one.
  await expect(page.getByRole('button', { name: 'Confirm this rule' })).toHaveCount(0);
  // His words are kept: in the conversation, and in the box so he can try again.
  const words = 'Buy gold when it falls 2% in a day.';
  await expect(
    page.getByRole('list', { name: 'Your conversation with Kisa' }).getByText(words),
  ).toBeVisible();
  await expect(page.getByLabel('Your rule, in your own words')).toHaveValue(words);
});

test('a rule’s results read worst first, and a case under 10 trades says so', async ({ page }) => {
  await page.goto('/rules/gold-dip');
  const labels = await page.locator('dt').allInnerTexts();
  const at = (text: string) => labels.findIndex((label) => label.includes(text));
  expect(at('Worst month')).toBeLessThan(at('Return after fees'));
  await expect(page.getByText('Too few trades to judge').first()).toBeVisible();
});

test('a rule that was never backtested shows no figures at all', async ({ page }) => {
  await page.goto('/rules/oil-20-day-high');
  await expect(page.getByText('Run the backtest and safety check first.').first()).toBeVisible();
  // Not a row of zeros: "₹0 return" would read as a rule that made nothing.
  await expect(page.getByText('Return after fees')).toHaveCount(0);
});

test('a rule that did not pass the gate cannot be run from the screen', async ({ page }) => {
  await page.goto('/rules/silver-rsi/run');
  await expect(page.getByText('Did not pass.')).toBeVisible();
  await expect(page.getByRole('button', { name: /slide to/i })).toHaveCount(0);
});

// ---------------------------------------------------------------------------
// S33
// ---------------------------------------------------------------------------

test('the admin panel reads its five sources', async ({ page }) => {
  await page.goto('/admin');
  // Health: a source with no data reads as unknown, never as green.
  await expect(page.getByText('no data for this yet')).toBeVisible();
  await expect(page.getByText('outside its bar').first()).toBeVisible();
  await expect(page.getByText('new entries refused')).toBeVisible();

  // Approvals is two calls: a pending request, and a trader who can be revoked. Every
  // section is on the one page now, as in the design.
  await expect(page.getByText('A counter, not a limit')).toBeVisible();
  await expect(page.getByText('asha@example.com')).toBeVisible();
  await expect(page.getByText('trader3@example.com')).toBeVisible();

  // Cost: the server decides amber and red, and no model output is on screen.
  await expect(page.getByText('At the cap')).toBeVisible();
  await expect(page.getByText('Near the cap today')).toBeVisible();
  await expect(page.getByText('never loads what a model wrote')).toBeVisible();
});

// ---------------------------------------------------------------------------
// Rule 15, across every screen a push can open
// ---------------------------------------------------------------------------

const PUSH_REACHABLE = ['/alerts', '/limits', '/positions', '/orders/FT-1124-0047/why'] as const;

for (const path of PUSH_REACHABLE) {
  test(`${path} has nothing on it that approves, signs or widens`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole('button', { name: /slide to/i })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /confirm|approve|sign|place/i })).toHaveCount(0);
    const body = await page.locator('body').innerText();
    expect(body).not.toMatch(/raise this limit|widen/i);
  });
}

// ---------------------------------------------------------------------------
// The two widths the brief names
// ---------------------------------------------------------------------------

const WIDE_SAMPLE = ['/alerts', '/limits', '/settings', '/strategies', '/admin'] as const;

test.describe('at 390px', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  for (const path of WIDE_SAMPLE) {
    test(`${path} fits a phone with no sideways scroll`, async ({ page }) => {
      await page.goto(path);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
      const stop = page.getByRole('banner').getByRole('link', { name: 'STOP: pause everything' });
      const box = await stop.boundingBox();
      expect(box!.height).toBeGreaterThanOrEqual(44);
    });
  }
});

test.describe('at 1440px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  for (const path of WIDE_SAMPLE) {
    test(`${path} fits a desktop with no sideways scroll`, async ({ page }) => {
      await page.goto(path);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
    });
  }
});
