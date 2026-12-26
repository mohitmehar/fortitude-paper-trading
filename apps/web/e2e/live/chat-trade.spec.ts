import { expect, test, type Page, type Route } from '@playwright/test';

import { fromApp, slow } from '../support/live';

/**
 * Chat trade (`/trade/chat`) and the orb's chat, against the real api.
 *
 * The hermetic suite has no model, so the one model step - labelling his
 * message, `POST /v1/kisa/intent` - is answered here with the api's own reply
 * shape. Everything after it is real: the card comes from the engine's
 * preview, the review goes to the normal card page, the rules reader answers
 * as it does with no model (a plain refusal), and the real intent route, asked
 * with no model behind it, falls back to a question.
 *
 * With CHAT_SHOTS set to a folder, the screens are saved there as PNGs for the
 * pull request.
 */

const SHOTS = process.env.CHAT_SHOTS;

function label(over: Record<string, unknown>) {
  return {
    kind: 'trade',
    instrument: 'gold',
    side: 'buy',
    rupees_at_risk: '500',
    limit_price_rupees: null,
    amber: ['rupees_at_risk'],
    from_screen: [],
    missing: [],
    rule_text: null,
    say: 'Here it is as a trade card. The engine sizes it from what you risk.',
    fallback: false,
    reason: '',
    ...over,
  };
}

/** Answers the intent route with `reply`, and keeps every body the browser sent. */
async function stubIntent(page: Page, reply: (text: string) => Record<string, unknown>) {
  const sent: Record<string, unknown>[] = [];
  await page.route('**/api/v1/kisa/intent', async (route: Route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    sent.push(body);
    await route.fulfill({ json: reply(String(body.text)) });
  });
  return sent;
}

async function shot(page: Page, name: string, project: string, fullPage = true) {
  if (!SHOTS) return;
  await page.screenshot({ path: `${SHOTS}/${name}-${project}.png`, fullPage });
}

async function say(page: Page, words: string) {
  const box = page.getByRole('textbox', { name: 'Tell Kisa what you want' });
  // A tap before hydration does nothing on a first compile: try until it sends.
  await expect(async () => {
    await box.fill(words);
    await box.press('Enter');
    await expect(page.getByText(words, { exact: true }).last()).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
}

test('with no model behind it, the real intent route answers a plain question', async ({
  page,
}) => {
  const response = await page.request.post('/api/v1/kisa/intent', {
    headers: fromApp(),
    data: { text: 'Buy gold, risk 500' },
  });
  expect(response.status()).toBe(200);
  const body = (await response.json()) as Record<string, unknown>;
  expect(body.kind).toBe('question');
  expect(body.fallback).toBe(true);
  expect(body.instrument).toBeNull();
});

test('“gold RSI” is answered from the chart’s own candles, with no model', async ({
  page,
}, info) => {
  // Nothing is stubbed: the real intent route, the real ask route, the real candles.
  await page.goto('/trade/chat');
  await say(page, 'gold RSI');
  await slow(page.getByText(/^Gold RSI \(14\) is \d{1,3}\.\d on daily candles/)).toBeVisible();
  await expect(page.getByText(/^Gold RSI \(14\) is \d{1,3}\.\d on 1-hour candles/)).toBeVisible();
  // "and silver?" carries the RSI over from his own last question.
  await say(page, 'and silver?');
  await slow(page.getByText(/^Silver RSI \(14\) is .* on daily candles/)).toBeVisible();
  await say(page, 'what is the gold price now');
  await slow(page.getByText(/^Gold is at ₹[\d,]+\.\d\d per ounce \(\$/)).toBeVisible();
  await shot(page, 'chat-gold-rsi', info.project.name);
});

test('“market update” lists every market, with no model', async ({ page }, info) => {
  await page.goto('/trade/chat');
  await say(page, 'market update');
  const metals = page.getByText(/^Gold: ₹[\d,]+\.\d\d per ounce, .+\sSilver: .+\sOil: /);
  await slow(metals).toBeVisible();
  // Each market is on a line of its own.
  await expect(metals).toHaveCSS('white-space', /pre-line|preserve-breaks/);
  await expect(page.getByText(/Nasdaq 100: ₹[^]+S&P 500: ₹[^]+Tesla: ₹/).first()).toBeVisible();
  await shot(page, 'chat-market-update', info.project.name);
});

test('Hindi, a missing market and a “what if” are answered with no model', async ({
  page,
}, info) => {
  await page.goto('/trade/chat');
  await say(page, 'sona kitna hai');
  await slow(page.getByText(/^Gold is at ₹[\d,]+\.\d\d per ounce \(\$/)).toBeVisible();
  // A figure with no market gets a question back, and his next word answers it.
  await say(page, 'RSI?');
  await slow(page.getByText(/^(Which market\?|Gold RSI \(14\) is)/).first()).toBeVisible();
  await say(page, 'bitcoin price');
  await slow(page.getByText(/^Bitcoin isn't one of the markets here\./)).toBeVisible();
  await say(page, 'how much would I lose if silver falls 2%');
  await slow(page.getByText(/^A 2% fall would put Silver at ₹/).first()).toBeVisible();
  await shot(page, 'chat-what-if', info.project.name);
});

test('Trade has a Chat tab, and a typed trade becomes the engine’s card', async ({
  page,
}, info) => {
  const sent = await stubIntent(page, () => label({}));
  await page.goto('/trade/ticket');
  await slow(page.getByRole('navigation', { name: 'Ways to trade' })).toBeVisible();
  await page
    .getByRole('navigation', { name: 'Ways to trade' })
    .getByRole('link', { name: 'Chat' })
    .click();
  await slow(page.getByRole('heading', { level: 1, name: 'Chat trade' })).toBeVisible();
  await expect(page.getByText('Kisa never places anything.')).toBeVisible();

  await say(page, 'Buy gold, risk 500');
  const card = page.getByRole('region', { name: 'Gold trade card' });
  await slow(card).toBeVisible();
  await slow(card.getByText('Lose at the stop')).toBeVisible();
  // His stop from sign-up, not an amount Kisa picked: never amber.
  await expect(card.getByRole('button', { name: 'Confirm the risk' })).toHaveCount(0);
  await expect(card.getByText(/from Limits/)).toBeVisible();
  // Only his words went up, and no earlier reply of Kisa's.
  expect(sent[0]).toEqual({ text: 'Buy gold, risk 500' });

  // Amber first: the review is not reachable until he has confirmed each value.
  await expect(card.getByRole('button', { name: 'Review and slide →' })).toBeDisabled();
  await shot(page, 'chat-trade', info.project.name);
  // The edit step is Option A, as on Simple trade: leverage or capital on one slider.
  await card.getByRole('button', { name: 'Change leverage, capital or target' }).click();
  await expect(card.getByRole('slider', { name: 'Leverage' })).toBeVisible();
  await expect(card.getByText('Choose capital', { exact: true })).toBeVisible();
  await card.getByRole('button', { name: 'Confirm the stop' }).click();

  const blocked = await card.getByRole('note').count();
  test.skip(blocked > 0, 'the risk engine blocked this card on the fixture prices');
  const review = card.getByRole('link', { name: 'Review and slide →' });
  await expect(review).toHaveAttribute('href', /^\/trade\/card\?.*instrument=gold.*from=chat/);
  await review.click();
  await slow(page.getByRole('heading', { level: 1, name: 'Review this trade' })).toBeVisible();
});

test('a limit waits for his price, and a rule goes to the rules reader', async ({ page }, info) => {
  // A rupee price just under the live one, from the api's own rate, so it rests.
  const today = await page.request.get('/api/v1/candles?symbol=silver&resolution=1d');
  expect(today.status()).toBe(200);
  const entry = ((await today.json()) as { defaults: { buy: { entry: string } } }).defaults.buy
    .entry;
  const priced = await page.request.get(`/api/v1/rupee-price?symbol=silver&price=${entry}`);
  expect(priced.status()).toBe(200);
  const paise = Number(((await priced.json()) as { paise: string }).paise);
  const limit = String(Math.floor((paise / 100) * 0.995));

  await stubIntent(page, (text) =>
    text.includes('RSI')
      ? label({
          kind: 'rule',
          side: 'buy',
          rupees_at_risk: null,
          amber: [],
          rule_text: text,
          say: 'That’s a rule, not a trade, because it waits for something to happen. Here is how I read it.',
        })
      : label({
          kind: 'limit',
          instrument: 'silver',
          rupees_at_risk: null,
          limit_price_rupees: limit,
          amber: ['limit_price_rupees'],
          say: 'That’s a limit order: nothing is bought now. It waits for your price, then opens with its stop already in place.',
        }),
  );
  await page.goto('/trade/chat');
  await say(page, `Buy silver if it drops to ₹${limit}`);
  const card = page.getByRole('region', { name: 'Silver trade card' });
  await slow(card).toBeVisible();
  await slow(card.getByText('Lose at the stop')).toBeVisible();
  await expect(card.getByRole('button', { name: 'Confirm the limit price' })).toBeVisible();

  await say(page, 'Buy gold when RSI is under 30');
  await slow(page.getByText('That’s a rule, not a trade')).toBeVisible();
  // No model here: the reader refuses plainly, and nothing can be saved.
  await slow(page.getByText(/not available|can’t|cannot/i).last()).toBeVisible();
  await expect(page.getByRole('button', { name: /Save as a rule/ })).toHaveCount(0);
  await shot(page, 'chat-limit-rule', info.project.name);
});

test('the orb opens the same chat on any screen, with that screen’s market', async ({
  page,
}, info) => {
  const sent = await stubIntent(page, () =>
    label({ instrument: 'silver', from_screen: ['instrument'], rupees_at_risk: '300' }),
  );
  await page.goto('/trade/chart/silver');
  const orb = page.getByRole('button', { name: 'Kisa, your guide' });
  await slow(orb).toBeVisible();
  const dialog = page.getByRole('dialog', { name: 'Chat with Kisa' });
  await expect(async () => {
    await orb.click();
    await expect(dialog).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
  await say(page, 'buy this, risk 300');
  await slow(dialog.getByRole('region', { name: 'Silver trade card' })).toBeVisible();
  expect(sent[0]).toEqual({ text: 'buy this, risk 300', screen: { instrument: 'silver' } });
  await expect(dialog.getByRole('button', { name: 'Confirm the market' })).toBeVisible();
  await shot(page, 'orb-chat', info.project.name, false);

  // A page wider than the screen leaves the sheet's close button off a phone.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await dialog.getByRole('button', { name: 'Close the chat' }).click();
  await expect(dialog).toBeHidden();
  await page.goto('/positions');
  await slow(orb).toBeVisible();
  await expect(async () => {
    await orb.click();
    await expect(dialog).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});
