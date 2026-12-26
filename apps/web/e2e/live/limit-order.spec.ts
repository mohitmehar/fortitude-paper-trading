import { expect, test, type Page } from '@playwright/test';

import { fromApp, goldToday, slow } from '../support/live';

/** "₹3,49,607" for 34960700 paise, rounded to the nearest rupee as the ladder shows it. */
function rupees(paise: string): string {
  const whole = Math.floor((Number(paise) + 50) / 100);
  return `₹${whole.toLocaleString('en-IN')}`;
}

/**
 * A limit order reaches the engine at the price he set (T14), against the real
 * api. Before this, the proxy dropped the price and every card was built at the
 * live price. A buy limit between the stop and the live price waits for its
 * price, and the card says so in the engine's own words.
 */

async function limitBelowMarket(page: Page): Promise<{ limit: string; stop: string }> {
  const today = await goldToday(page);
  const { entry, stop } = today.defaults.buy;
  // Halfway between the stop and the live price: below the market, above the
  // stop. The engine snaps it to the tick, never paying more.
  const limit = ((Number(entry) + Number(stop)) / 2).toFixed(2);
  return { limit, stop };
}

test('a limit is built at his price and waits for it', async ({ page }) => {
  const { limit, stop } = await limitBelowMarket(page);
  const response = await page.request.post('/api/v1/cards/preview', {
    headers: fromApp(),
    data: {
      instrument: 'gold',
      side: 'buy',
      maxLossPaise: '50000',
      entry: limit,
      stop,
      leverage: 3,
      marginMode: 'isolated',
      orderType: 'limit',
    },
  });
  expect(response.status()).toBe(200);
  const card = (await response.json()) as {
    orderType: string;
    rests: boolean;
    entry: string;
    entryPaise: string;
    details: { key: string; value?: string }[];
  };
  expect(card.orderType).toBe('limit');
  expect(card.rests).toBe(true);
  expect(Number(card.entry)).toBeLessThanOrEqual(Number(limit));
  const order = card.details.find((d) => d.key === 'Order');
  expect(order?.value).toBeTruthy();
  expect(JSON.stringify(card)).not.toMatch(/not available yet/);

  await page.goto(
    `/trade/card?instrument=gold&side=buy&max_loss=50000&stop=${stop}&entry=${limit}&order_type=limit&from=ticket`,
  );
  const ladder = page.getByRole('region', { name: 'Where it closes' });
  await slow(ladder).toContainText('waits for its price');
  // Rupees first: the ladder shows the api's rupee entry; dollars sit in Details.
  await expect(ladder).toContainText(rupees(card.entryPaise));
  const article = page.getByRole('article', { name: /Trade card/ });
  await article.getByRole('button', { name: /Details/ }).click();
  await expect(article).toContainText(order!.value!);
});

test('a stop-limit is refused in one sentence, and nothing is built', async ({ page }) => {
  const { limit, stop } = await limitBelowMarket(page);
  const response = await page.request.post('/api/v1/cards/preview', {
    headers: fromApp(),
    data: {
      instrument: 'gold',
      side: 'buy',
      maxLossPaise: '50000',
      entry: limit,
      stop,
      leverage: 3,
      orderType: 'stop_limit',
    },
  });
  expect(response.status()).toBe(422);
  const body = (await response.json()) as { detail?: string };
  expect(body.detail).toMatch(/not available yet/);
});
