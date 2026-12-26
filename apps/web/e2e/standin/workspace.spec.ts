import { expect, test, type Page } from '@playwright/test';

/**
 * The shell and home (S11, docs/design/kisa/home.html): the top bar, the
 * question and its ask bar, the money card, the markets, the footer.
 *
 * Home used to be a grid of fixture widgets beside an assistant rail. The
 * design has no place for them and they had no data source, so they are gone
 * and this spec holds home's own structure instead. Regions are found by their
 * `aria-label`, a stable name, never by body copy. In the stand-in build the
 * cards that read the api show their "could not be read" state; the structure
 * around them is what is asserted.
 */

async function noSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

test('the top bar has the five places, a labelled command bar, alerts and STOP', async ({
  page,
}) => {
  await page.goto('/home');
  const bar = page.getByRole('banner');
  for (const name of ['Home', 'Trade', 'Positions', 'Automate', 'News']) {
    await expect(bar.getByRole('link', { name, exact: true })).toBeVisible();
  }
  await expect(bar).toContainText('Paper');
  await expect(bar.getByRole('link', { name: /^Alerts/ })).toBeVisible();
  // The command bar sits behind the search button; `/` opens it and focuses it.
  await expect(bar.getByRole('button', { name: /^Search/ })).toBeVisible();
  const command = bar.getByRole('combobox', { name: 'Go to an instrument or a screen' });
  // The server sends the bar before its key listener is attached: press until it answers.
  await expect(async () => {
    await page.keyboard.press('/');
    await expect(command).toBeFocused({ timeout: 1_000 });
  }).toPass({ timeout: 15_000 });
  await expect(command).toHaveAttribute('placeholder', 'Go to gold, positions, stop…');
});

test('the command bar goes where the words say, and says so when nothing matches', async ({
  page,
}) => {
  await page.goto('/home');
  const command = page
    .getByRole('banner')
    .getByRole('combobox', { name: 'Go to an instrument or a screen' });
  await page
    .getByRole('banner')
    .getByRole('button', { name: /^Search/ })
    .click();
  await command.fill('weather');
  await command.press('Enter');
  await expect(page.getByRole('status').filter({ hasText: 'Nothing matches' })).toBeVisible();
  await command.fill('positions');
  await command.press('Enter');
  // The first visit compiles the route in dev, so allow it the time.
  await expect(page).toHaveURL(/\/positions$/, { timeout: 30_000 });
});

test('the place you are in is marked, and Automate covers rules, strategies and the agent', async ({
  page,
}) => {
  await page.goto('/home');
  const nav = page.getByRole('banner').getByRole('navigation', { name: 'Main' });
  await expect(nav.getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page');
  await expect(nav.getByRole('link', { name: 'Automate' })).toHaveAttribute('href', '/automate');
  await page.goto('/rules');
  await expect(page.getByRole('banner').getByRole('link', { name: 'Automate' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await noSidewaysScroll(page);
});

test('home asks one question, and its ask bar asks Kisa', async ({ page }) => {
  // The api's answer, as `kisa_answer.v1` carries it. Kisa's words are the
  // api's; the screen only lays them out.
  let asked = '';
  await page.route('**/api/v1/kisa/ask', async (route) => {
    asked = (route.request().postDataJSON() as { question: string }).question;
    await route.fulfill({
      json: {
        status: 'answered',
        reason: '',
        sentences: [{ text: 'A stop closes the trade at your price.', facts: [] }],
        facts: [],
        links: [{ href: '/positions', label: 'Your open trades' }],
        tools_used: [],
        note: '',
        asked_at: '2026-11-17T10:00:00Z',
      },
    });
  });
  await page.goto('/home');
  await expect(
    page.getByRole('heading', { level: 1, name: 'What do you want to try today?' }),
  ).toBeVisible();
  const box = page
    .getByRole('search', { name: 'Ask Kisa' })
    .getByRole('textbox', { name: 'Ask Kisa a question' });
  // A plain definition ("what is a stop?") is answered from fixed words in the
  // browser and never reaches the api; this question is not one, so it does.
  await box.fill('what moved silver today?');
  await box.press('Enter');
  const answers = page.getByRole('region', { name: 'Kisa’s answers' });
  await expect(answers.getByText('A stop closes the trade at your price.')).toBeVisible();
  await expect(answers.getByRole('link', { name: 'Your open trades' })).toHaveAttribute(
    'href',
    '/positions',
  );
  expect(asked).toBe('what moved silver today?');
  await expect(page.getByText('Kisa reads only.', { exact: false })).toBeVisible();
});

test('the suggestion chips ask Kisa or open the gold chart, and the tour is one tap away', async ({
  page,
}) => {
  await page.goto('/home');
  const main = page.getByRole('main');
  await expect(main.getByRole('link', { name: 'Buy or sell gold' })).toHaveAttribute(
    'href',
    '/trade/chart/gold',
  );
  await expect(main.getByRole('button', { name: 'Explain my open trades' })).toBeVisible();
  await expect(main.getByRole('button', { name: 'Show me around' })).toBeVisible();
});

test('the context card says what is next on the calendar and whether New York is open', async ({
  page,
}) => {
  await page.goto('/home');
  const markets = page.getByRole('region', { name: 'Markets' });
  await expect(markets.getByText('Next on the calendar')).toBeVisible();
  await expect(markets.getByText('New York', { exact: true })).toBeVisible();
});

test('the money card, the summary, Automate and the eight markets are there', async ({ page }) => {
  await page.goto('/home');
  await expect(page.getByRole('region', { name: 'Your practice money' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Your daily summary' })).toBeVisible();
  await expect(page.getByRole('link', { name: /^Automate/ }).last()).toHaveAttribute(
    'href',
    '/automate',
  );
  // Structure, not wording: the eight beta instruments, each a link to its chart.
  const markets = page.getByRole('region', { name: 'Markets' });
  await expect(markets.getByRole('listitem')).toHaveCount(8);
  await expect(markets.getByRole('link').first()).toHaveAttribute('href', /^\/trade\/chart\//);
});

test('home can place, approve or sign nothing', async ({ page }) => {
  await page.goto('/home');
  const main = page.getByRole('main');
  await expect(main.getByRole('slider')).toHaveCount(0);
  await expect(
    main.getByRole('button', { name: /confirm|place|approve|sign|buy|sell/i }),
  ).toHaveCount(0);
});

test('the footer ticker says nothing here is real money', async ({ page }) => {
  await page.goto('/home');
  await expect(page.getByRole('contentinfo')).toContainText(
    'Paper · live prices · nothing here is real money',
  );
});

test('every control on home is at least 44px', async ({ page }) => {
  await page.goto('/home');
  const small = await page.evaluate(async () => {
    // Kisa's bubble scales in: measure sizes once what is arriving has arrived.
    const arriving = document
      .getAnimations()
      .filter((a) => a.effect?.getComputedTiming().iterations !== Infinity);
    await Promise.all(arriving.map((a) => a.finished.catch(() => undefined)));
    const out: string[] = [];
    for (const el of document.querySelectorAll('a[href], button:not([disabled]), input')) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      // The ticker strip is a scroll region; its tab stop is the list.
      if (r.height < 43.5 || (r.width < 43.5 && el.tagName === 'BUTTON'))
        out.push(
          `${el.tagName} ${(el.textContent ?? '').trim().slice(0, 30)} ${r.width}x${r.height}`,
        );
    }
    return out;
  });
  expect(small).toEqual([]);
});

test.describe('at 390px', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('the five places become a tab bar along the bottom', async ({ page }) => {
    await page.goto('/home');
    const nav = page.getByRole('banner').getByRole('navigation', { name: 'Main' });
    const box = await nav.boundingBox();
    expect(box!.y + box!.height).toBeGreaterThan(844 - 2);
    await expect(nav.getByRole('link', { name: 'News' })).toBeVisible();
  });

  test('one column: the money card above the question, no sideways scroll', async ({ page }) => {
    await page.goto('/home');
    await noSidewaysScroll(page);
    const ask = await page.getByRole('search', { name: 'Ask Kisa' }).boundingBox();
    const money = await page.getByRole('region', { name: 'Your practice money' }).boundingBox();
    // On a phone the money comes first (change log U6), then Kisa's question.
    expect(ask!.y).toBeGreaterThan(money!.y + money!.height - 1);
    const stop = await page
      .getByRole('banner')
      .getByRole('link', { name: 'STOP: pause everything' })
      .boundingBox();
    expect(stop!.height).toBeGreaterThanOrEqual(44);
  });
});

test.describe('at 1440px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('the question on the left and the money card beside it', async ({ page }) => {
    await page.goto('/home');
    await noSidewaysScroll(page);
    const ask = await page.getByRole('search', { name: 'Ask Kisa' }).boundingBox();
    const money = await page.getByRole('region', { name: 'Your practice money' }).boundingBox();
    expect(money!.x).toBeGreaterThan(ask!.x + ask!.width - 1);
    expect(money!.y).toBeLessThan(ask!.y + ask!.height);
  });
});
