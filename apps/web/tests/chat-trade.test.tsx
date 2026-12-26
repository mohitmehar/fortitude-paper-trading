import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ChatTrade } from '../components/kisa/chat-trade';
import { readIntent } from '../lib/api/browser';
import { decodeChatIntent } from '../lib/api/decode/chat';
import { buildsCard, cardAmber, previousWords, screenInstrument } from '../lib/chat-trade';
import { parseDraft } from '../lib/draft';
import type { ChatIntent } from '../lib/wire/chat';

vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

/**
 * Chat trade: the label from `POST /v1/kisa/intent` is read strictly, code
 * decides what is amber and whether a card can be built, and only his own
 * words go back up (rule 3).
 */

const WIRE = {
  kind: 'trade',
  instrument: 'gold',
  side: 'buy',
  rupees_at_risk: '500',
  limit_price_rupees: null,
  amber: ['rupees_at_risk'],
  from_screen: [],
  missing: [],
  rule_text: null,
  say: 'Here it is as a trade card.',
  fallback: false,
  reason: '',
};

function intent(over: Partial<ChatIntent> = {}): ChatIntent {
  return { ...decodeChatIntent(WIRE), ...over };
}

describe('the intent decoder', () => {
  it('reads the api’s label', () => {
    const got = decodeChatIntent(WIRE);
    expect(got.kind).toBe('trade');
    expect(got.instrument).toBe('gold');
    expect(got.rupeesAtRisk).toBe('500');
    expect(got.amber).toEqual(['rupees_at_risk']);
  });

  it('refuses a kind, a market or a number it does not know', () => {
    expect(() => decodeChatIntent({ ...WIRE, kind: 'order' })).toThrow();
    expect(() => decodeChatIntent({ ...WIRE, instrument: 'bitcoin' })).toThrow();
    expect(() => decodeChatIntent({ ...WIRE, rupees_at_risk: '₹500' })).toThrow();
    expect(() => decodeChatIntent({ ...WIRE, limit_price_rupees: '4e3' })).toThrow();
    expect(() => decodeChatIntent({ ...WIRE, amber: ['leverage'] })).toThrow();
    expect(() => decodeChatIntent({ ...WIRE, fallback: 'no' })).toThrow();
  });
});

describe('what code decides', () => {
  it('keeps the stop amber, and never the risk: that is his stop from sign-up', () => {
    expect(cardAmber(intent())).toEqual(['stop']);
    expect(cardAmber(intent({ rupeesAtRisk: null, amber: [] }))).toEqual(['stop']);
    expect(cardAmber(intent({ amber: ['instrument', 'side'] }))).toEqual([
      'instrument',
      'side',
      'stop',
    ]);
  });

  it('keeps a market taken from his screen amber', () => {
    expect(cardAmber(intent({ fromScreen: ['instrument'] }))).toEqual(['instrument', 'stop']);
  });

  it('builds a card only for a complete trade or limit', () => {
    expect(buildsCard(intent())).toBe(true);
    expect(buildsCard(intent({ kind: 'limit', limitPriceRupees: '4000' }))).toBe(true);
    expect(buildsCard(intent({ kind: 'limit', limitPriceRupees: null }))).toBe(false);
    expect(buildsCard(intent({ instrument: null }))).toBe(false);
    expect(buildsCard(intent({ missing: ['side'] }))).toBe(false);
    expect(buildsCard(intent({ kind: 'rule' }))).toBe(false);
    expect(buildsCard(intent({ kind: 'question' }))).toBe(false);
  });

  it('follows up with his own last message only', () => {
    expect(previousWords([])).toBeUndefined();
    expect(previousWords(['Buy gold when RSI is under 30', 'and silver?'])).toBe('and silver?');
  });

  it('reads the market from the screen’s address, never from his words', () => {
    expect(screenInstrument('/trade/chart/silver', '')).toBe('silver');
    expect(screenInstrument('/trade/ticket', '?instrument=crude')).toBe('crude');
    expect(screenInstrument('/trade/chart/bitcoin', '')).toBeUndefined();
    expect(screenInstrument('/positions', '')).toBeUndefined();
  });

  it('carries a chat card to the normal card page', () => {
    const draft = parseDraft({
      instrument: 'gold',
      side: 'buy',
      max_loss: '50000',
      stop: '2000.5',
      from: 'chat',
    });
    expect(draft?.from).toBe('chat');
  });
});

describe('the request', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('sends his words, his previous words and the screen, and nothing Kisa said', async () => {
    const fetch = vi.fn(async () => new Response(JSON.stringify(WIRE), { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    await readIntent('How would that have done?', {
      previousText: 'Buy gold when RSI is under 30',
      screenInstrument: 'gold',
    });
    const [path, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe('/api/v1/kisa/intent');
    expect(JSON.parse(String(init.body))).toEqual({
      text: 'How would that have done?',
      previous_text: 'Buy gold when RSI is under 30',
      screen: { instrument: 'gold' },
    });
  });
});

describe('the screen', () => {
  it('says Kisa never places anything, and offers one starter of each kind', () => {
    const html = renderToStaticMarkup(<ChatTrade />);
    expect(html).toContain('Kisa never places anything.');
    expect(html).toContain('Buy gold, risk 500');
    expect(html).toContain('Buy silver if it drops to ₹4,000');
    expect(html).toContain('Buy gold when RSI is under 30');
    expect(html).not.toMatch(/delta/i);
  });
});
