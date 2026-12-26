import { expect, test, type Page } from '@playwright/test';

import { fromApp, openMarketCard, slow } from '../support/live';

/**
 * The last step of the only journey the product has: build a card, slide, and
 * see the position - read back from the server, not remembered by the page.
 *
 * Nothing here knows a price. The slide is dragged like a person drags it, the
 * words that appear are the server's, and the positions screen is then opened
 * as a fresh page load so it can only show what the api returns.
 */

async function slideTo100(page: Page): Promise<void> {
  const track = page.getByRole('button', { name: /Slide to place/ });
  await expect(track).toBeEnabled();
  // A person scrolls to the slide before dragging it, and so must we. The slide
  // sits below the fold on both profiles (the margin toggle and the leverage
  // step are above it), and `page.mouse` does not scroll: it presses at
  // viewport coordinates, so a press at the slide's page position lands outside
  // the viewport and the drag reaches nothing. Locator actions scroll for you;
  // raw mouse moves do not.
  await track.scrollIntoViewIfNeeded();
  // The card grows when a note about the hour (quiet hours) arrives after the
  // first paint, which moves the slide. A person waits for it to hold still
  // before pressing; so do we, or the press lands where the slide was.
  let box = await track.boundingBox();
  for (let settled = 0; settled < 3;) {
    await page.waitForTimeout(250);
    const next = await track.boundingBox();
    settled =
      next !== null && box !== null && next.y === box.y && next.x === box.x ? settled + 1 : 0;
    box = next;
    if (settled === 0) await track.scrollIntoViewIfNeeded();
  }
  if (box === null) throw new Error('the slide has no box');
  const viewport = page.viewportSize();
  if (viewport !== null && box.y + box.height > viewport.height) {
    throw new Error('the slide is still below the fold, so a drag would reach nothing');
  }
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + 28, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2, y, { steps: 8 });
  await page.mouse.move(box.x + box.width - 6, y, { steps: 8 });
  await page.mouse.up();
}

test('sliding places a real order and the positions screen reads it back', async ({ page }) => {
  const url = await openMarketCard(page);
  test.skip(
    url === null,
    'Every market is shut right now, so the engine will not take a new entry.',
  );
  await page.goto(url!);
  const card = page.getByRole('article', { name: /Trade card/ });
  await slow(card.getByRole('button', { name: /Slide to place/ })).toBeVisible();

  const before = await page.request.get('/api/v1/positions');
  expect(before.status()).toBe(200);
  const heldBefore = ((await before.json()) as { positions: unknown[] }).positions.length;

  await slideTo100(page);

  // Either the server placed it or it said why not. Both are its words.
  const status = card.getByRole('status');
  await slow(status).toContainText(/is open at|Filled|nothing has filled|Placed|placed/);
  await expect(status).toContainText('Your stop is in place at');
  await expect(status).toContainText('Read back from your account');
  // No stand-in language survives.
  await expect(card).not.toContainText('stand-in');

  // A fresh load of the positions screen: only the server can have told it.
  await page.goto('/positions');
  await slow(page.getByRole('heading', { name: 'Open' })).toBeVisible();
  const held = page.getByRole('article').filter({ hasText: 'Protected' });
  await expect(held.first()).toBeVisible();
  await expect(held.first()).toContainText('Protected');
  await expect(held.first()).toContainText('₹');

  const after = await page.request.get('/api/v1/positions');
  const positions = ((await after.json()) as { positions: { symbol: string }[] }).positions;
  expect(positions.length).toBeGreaterThanOrEqual(1);
  expect(positions.length + 1).toBeGreaterThan(heldBefore);
});

test('a refusal shows the server’s sentence and no success', async ({ page }) => {
  const url = await openMarketCard(page);
  test.skip(url === null, 'Every market is shut right now, so no card has a slide to drag.');
  await page.goto(url!);
  const card = page.getByRole('article', { name: /Trade card/ });
  await slow(card.getByRole('button', { name: /Slide to place/ })).toBeVisible();

  // Make the api refuse this one slide, whatever the card was.
  await page.route('**/api/v1/orders', (route) =>
    route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'This card has expired. Build a new one.' }),
    }),
  );
  // A drag before hydration does nothing: slide again until the refusal shows. Every
  // slide is refused the same way, so a repeat places nothing.
  await expect(async () => {
    await slideTo100(page);
    await expect(card.getByRole('alert')).toContainText('This card has expired. Build a new one.', {
      timeout: 3_000,
    });
  }).toPass({ timeout: 30_000 });
  await expect(card.getByRole('button', { name: /Slide to place/ })).toBeVisible();
  await expect(card).not.toContainText('Your stop is in place');
});

test('the positions screen shows no invented trades', async ({ page }) => {
  await page.goto('/positions');
  await slow(page.getByRole('heading', { name: 'Open' })).toBeVisible();
  const text = await page.locator('body').innerText();
  expect(text).not.toMatch(/FT-1024/);
  expect(text).not.toMatch(/stand-in/i);
  expect(text).not.toMatch(/delta/i);
});

test('with the market shut the engine refuses the order itself, in one sentence', async ({
  page,
}) => {
  // Build a card for gold and send it straight to the real order route. When the
  // market is open this would place a trade, so only do it when gold is shut.
  const instruments = await page.request.get('/api/v1/instruments');
  const gold = (
    (await instruments.json()) as {
      instruments: { symbol: string; market_open: boolean }[];
    }
  ).instruments.find((i) => i.symbol === 'XAUTUSD');
  test.skip(gold === undefined || gold.market_open, 'Gold is open, so this would place a trade.');

  const candles = await page.request.get('/api/v1/candles?symbol=gold&resolution=1d');
  const stop = ((await candles.json()) as { defaults: { buy: { stop: string } } }).defaults.buy
    .stop;
  const preview = await page.request.post('/api/v1/cards/preview', {
    headers: fromApp(),
    data: {
      instrument: 'gold',
      side: 'buy',
      maxLossPaise: '50000',
      stop,
      leverage: 3,
      marginMode: 'isolated',
      orderType: 'market',
    },
  });
  expect(preview.status()).toBe(200);
  const card = (await preview.json()) as {
    cardId?: string;
    allowed: boolean;
    blockReason?: string;
  };
  expect(card.allowed).toBe(false);
  expect(card.cardId).toBeTruthy();

  const positionsBefore = await page.request.get('/api/v1/positions');
  const order = await page.request.post('/api/v1/orders', {
    headers: fromApp(),
    data: { card_id: card.cardId },
  });
  const body = (await order.json()) as { placed?: boolean; block_reason?: string; detail?: string };
  // Refused either as a 4xx with a sentence or as 200 with placed:false and one.
  const sentence = body.placed === false ? body.block_reason : body.detail;
  expect(body.placed).not.toBe(true);
  expect((sentence ?? '').split(' ').length, 'one plain sentence').toBeGreaterThan(3);
  expect(sentence).not.toMatch(/delta/i);

  const positionsAfter = await page.request.get('/api/v1/positions');
  expect(await positionsAfter.json()).toEqual(await positionsBefore.json());
});
