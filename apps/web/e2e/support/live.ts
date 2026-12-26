import { expect, test, type Page } from '@playwright/test';

/**
 * Helpers for the live specs, which run against the real api.
 *
 * Nothing here knows a price. The specs ask the app for today's lines and build
 * their drafts from the answer, so they hold on any day the market has a price.
 */

/**
 * The headers a write from one of our own pages carries.
 *
 * `page.request` is not a page: it sends no `Origin` and no `Sec-Fetch-Site`, and
 * the web server refuses a write with a session that says neither (ADR 0013), as
 * a forged one would. A spec that posts straight to a route says where it is from.
 */
export function fromApp(): Record<string, string> {
  const base = test.info().project.use.baseURL;
  if (base === undefined) throw new Error('the project has no baseURL');
  return { origin: new URL(base).origin };
}

/** The first request to each route pays a cold compile under `next dev`. */
export const slow = expect.configure({ timeout: 25_000 });

interface Candles {
  markPrice: string;
  marketOpen: boolean;
  priceAgeMs: number;
  defaults: Record<'buy' | 'sell', { entry: string; stop: string; target: string }>;
  defaultMaxLossPaise: string;
}

export async function goldToday(page: Page): Promise<Candles> {
  const response = await page.request.get('/api/v1/candles?symbol=gold&resolution=1d');
  expect(response.status(), 'the candles route should answer').toBe(200);
  return (await response.json()) as Candles;
}

/** A market-order draft for gold, buying, with the stop a day's typical move away. */
export async function goldCard(page: Page, extra = ''): Promise<string> {
  const today = await goldToday(page);
  return `/trade/card?instrument=gold&side=buy&max_loss=50000&stop=${today.defaults.buy.stop}&order_type=market${extra}`;
}

/** The rupees the engine says a draft risks, straight from its own card route. */
export async function engineCard(
  page: Page,
  draft: Record<string, unknown>,
): Promise<{ max_loss_paise: number; margin_paise: number; contracts: number; allowed: boolean }> {
  const response = await page.request.post('/api/v1/cards', {
    data: draft,
    headers: { 'content-type': 'application/json', ...fromApp() },
  });
  expect(response.status(), 'the engine should build the card').toBe(200);
  return response.json();
}

/** "₹498" for 49800 paise: rounded up to the rupee, in integers. */
export function rupeesUp(paise: number): string {
  return `₹${Math.floor((paise + 99) / 100).toLocaleString('en-IN')}`;
}

/**
 * A card URL for the first instrument whose market is open right now, or null.
 *
 * Markets are shut at weekends, and the engine refuses new entries then (that
 * is the point). A spec that needs a real placement asks here and skips with
 * the reason when there is nothing to place, rather than pretending.
 */
export async function openMarketCard(page: Page): Promise<string | null> {
  const response = await page.request.get('/api/v1/instruments');
  expect(response.status()).toBe(200);
  const { instruments } = (await response.json()) as {
    instruments: { symbol: string; market_open: boolean; mark: string | null }[];
  };
  const ids: Record<string, string> = {
    XAUTUSD: 'gold',
    SLVONUSD: 'silver',
    OILUSD: 'crude',
    QQQBUSD: 'qqqx',
    SPYBUSD: 'spyx',
    NVDABUSD: 'nvdax',
    TSLABUSD: 'tslax',
    AAPLBUSD: 'aaplx',
  };
  const open = instruments.find((i) => i.market_open && i.mark !== null && ids[i.symbol]);
  if (open === undefined) return null;
  const id = ids[open.symbol]!;
  const today = await page.request.get(`/api/v1/candles?symbol=${id}&resolution=1d`);
  expect(today.status()).toBe(200);
  const body = (await today.json()) as { defaults: { buy: { stop: string } } };
  return `/trade/card?instrument=${id}&side=buy&max_loss=50000&stop=${body.defaults.buy.stop}&order_type=market`;
}
