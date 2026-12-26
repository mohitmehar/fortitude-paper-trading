import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

import { SwitchOnForm } from '../components/marketplace/switch-on-form';
import { RunControls } from '../components/rules/run-controls';
import { switchOnStrategy } from '../lib/api/actions';
import {
  fetchSwitchOnPreviewAt,
  pauseRule,
  requestRuleBacktest,
  resumeRule,
  rulesSwitchOnPath,
  saveRuleVersion,
} from '../lib/api/browser';
import { decodeSwitchOnDefaults, decodeSwitchOnPreview } from '../lib/api/decode/marketplace';
import { decodeRuleBacktest } from '../lib/api/decode/rules';
import { standIn } from '../lib/server/wire';
import { ruleDocument, ruleSwitchOnDocument } from '../lib/server/wire/rules';

/**
 * "Run on paper" for one of his own rules is real now (P3, S19).
 *
 * It used to be a demo: the slide set a flag and said nothing had started.
 * The slide now posts `confirm: true` to `POST /v1/rules/{id}/switch-on`, which
 * signs the mandate and starts the run, or refuses with one sentence. These
 * tests pin the three things that make that safe:
 *
 * 1. **What goes up is exactly the api's `SwitchOnBody`**: snake_case whole
 *    rupees, `approval`, and `confirm` only on the slide. The api is
 *    `extra=forbid`, so anything else is a 422 - which is how the re-price
 *    used to fail silently against the real api while the stand-in, which
 *    accepted both spellings, kept the tests green.
 * 2. **A refusal is the server's sentence**, not ours, and nothing reads as
 *    started unless the answer carries a run.
 * 3. **Confirm-each is the default and automatic stays locked** until the
 *    server says K4 is met.
 */

type Sent = { url: string; body: unknown };

function stubFetch(status: number, answer: unknown): Sent[] {
  const sent: Sent[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      sent.push({
        url,
        body: init?.body === undefined ? undefined : JSON.parse(String(init.body)),
      });
      return new Response(JSON.stringify(answer), {
        status,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
  return sent;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const PREVIEW = {
  rule_id: 'gold-dip',
  name: 'Buy gold on 2% falls',
  instrument: 'Gold',
  version: 2,
  budget_paise: 500_000,
  per_trade_paise: 10_000,
  per_trade_cap_paise: 10_000,
  daily_loss_paise: 25_000,
  daily_loss_cap_paise: 25_000,
  total_loss_paise: 75_000,
  worst_day_paise: 25_000,
  approval: 'confirm_each',
  expiry_days: 30,
  allowed: true,
};

describe('the body the switch-on sends is the api’s SwitchOnBody', () => {
  it('re-prices with snake_case whole rupees and no confirm', async () => {
    const sent = stubFetch(200, PREVIEW);
    await fetchSwitchOnPreviewAt(rulesSwitchOnPath('gold-dip'), {
      budgetRupees: '5000',
      perTradeRupees: '100',
      dailyLossRupees: '250',
      approval: 'confirm_each',
    });
    expect(sent).toEqual([
      {
        url: '/api/v1/rules/gold-dip/switch-on',
        body: {
          budget_rupees: 5000,
          per_trade_rupees: 100,
          daily_loss_rupees: 250,
          approval: 'confirm_each',
        },
      },
    ]);
  });

  it('leaves out a limit he cleared, so the server applies its own ceiling', async () => {
    const sent = stubFetch(200, PREVIEW);
    await fetchSwitchOnPreviewAt(rulesSwitchOnPath('gold-dip'), {
      budgetRupees: '',
      perTradeRupees: '',
    });
    // An empty budget is 0, so the server says "Set a budget first" - the
    // screen never picks a default of its own.
    expect(sent[0]?.body).toEqual({
      budget_rupees: 0,
      per_trade_rupees: null,
      daily_loss_rupees: null,
      approval: 'confirm_each',
    });
  });

  it('reads a rule’s preview, which says rule_id where a strategy says slug', () => {
    expect(decodeSwitchOnPreview(PREVIEW).slug).toBe('gold-dip');
  });
});

describe('the slide signs, and only the server decides whether it may', () => {
  it('posts confirm: true and returns the run and the server’s sentence', async () => {
    const message = 'Switched on. Each trade it suggests waits for you to confirm.';
    const sent = stubFetch(200, { ...PREVIEW, run_id: 'run-1', message });
    const done = await switchOnStrategy(rulesSwitchOnPath('gold-dip'), {
      budgetRupees: '5000',
      approval: 'confirm_each',
    });
    expect(sent[0]?.body).toMatchObject({
      budget_rupees: 5000,
      approval: 'confirm_each',
      confirm: true,
    });
    expect(done).toMatchObject({ ok: true, value: { message } });
  });

  it('carries a 409’s own sentence back as the refusal', async () => {
    const sentence = 'Gold already has a trade open.';
    stubFetch(409, { detail: sentence });
    const refused = await switchOnStrategy(rulesSwitchOnPath('gold-dip'), {
      budgetRupees: '5000',
      approval: 'confirm_each',
    });
    expect(refused).toEqual({ ok: false, message: sentence });
  });

  it('never reads a 200 without a run as switched on', async () => {
    stubFetch(200, PREVIEW);
    const result = await switchOnStrategy(rulesSwitchOnPath('gold-dip'), {
      budgetRupees: '5000',
      approval: 'confirm_each',
    });
    expect(result.ok).toBe(false);
  });
});

describe('pause, resume, backtest and a new version go to the rule’s own routes', () => {
  it('pauses and resumes with an empty body and reads the new status', async () => {
    const sent = stubFetch(200, {
      rule_id: 'gold-dip',
      run_id: 'run-1',
      status: 'paused',
      message: 'Paused. No new entries. Any stop you already have stays in place.',
    });
    const paused = await pauseRule('gold-dip');
    expect(paused.status).toBe('paused');
    expect(sent[0]).toEqual({ url: '/api/v1/rules/gold-dip/pause', body: {} });

    stubFetch(409, { detail: 'That rule is already running.' });
    await expect(resumeRule('gold-dip')).rejects.toMatchObject({
      status: 409,
      detail: 'That rule is already running.',
    });
  });

  it('asks for a backtest of one version, and computes nothing', async () => {
    const sent = stubFetch(200, {
      rule_id: 'gold-dip',
      version: 2,
      queued: true,
      message: 'Testing it now. The results land on this screen.',
    });
    const asked = await requestRuleBacktest('gold-dip', 2);
    expect(sent[0]).toEqual({ url: '/api/v1/rules/gold-dip/backtest', body: { version: 2 } });
    expect(asked.queued).toBe(true);
  });

  it('sends his words and settled values for a new version, never a parse', async () => {
    const sent = stubFetch(200, {
      rule_id: 'gold-dip',
      version: 3,
      changes: [],
      message: 'Saved as a new version.',
    });
    await saveRuleVersion('gold-dip', 'Buy gold when it falls 3%', [
      { caseId: 'case-1', field: 'stop' },
    ]);
    expect(sent[0]).toEqual({
      url: '/api/v1/rules/gold-dip/versions',
      body: {
        text: 'Buy gold when it falls 3%',
        acknowledged: false,
        confirm: [{ case_id: 'case-1', field: 'stop' }],
      },
    });
  });
});

describe('the stand-in answers these routes as the api does', () => {
  const q = new URLSearchParams();

  it('signs a rule that passed, and refuses one that did not with its sentence', () => {
    const on = standIn('POST', '/v1/rules/gold-dip/switch-on', q, {
      budget_rupees: 5000,
      confirm: true,
    });
    expect(on?.status).toBe(200);
    expect(on?.body).toMatchObject({ run_id: 'run-gold-dip', approval: 'confirm_each' });

    const refused = standIn('POST', '/v1/rules/silver-rsi/switch-on', q, {
      budget_rupees: 5000,
      confirm: true,
    });
    expect(refused?.status).toBe(409);
  });

  it('refuses a slide over the per-trade ceiling with the preview’s own reason', () => {
    const over = standIn('POST', '/v1/rules/gold-dip/switch-on', q, {
      budget_rupees: 5000,
      per_trade_rupees: 900,
      confirm: true,
    });
    expect(over?.status).toBe(409);
    expect(over?.body).toEqual({ detail: 'Most you lose on a trade is 2% of the budget.' });
  });

  it('pauses only a running rule, and resumes only a paused one', () => {
    expect(standIn('POST', '/v1/rules/gold-dip/pause', q, {})?.status).toBe(200);
    expect(standIn('POST', '/v1/rules/gold-dip/resume', q, {})?.status).toBe(409);
    expect(standIn('POST', '/v1/rules/silver-rsi/pause', q, {})?.status).toBe(409);
    expect(standIn('POST', '/v1/rules/nothing/pause', q, {})?.status).toBe(404);
  });

  it('refuses a new version with the api’s sentence while nothing can read a rule', () => {
    expect(standIn('POST', '/v1/rules/gold-dip/versions', q, { text: 'x' })?.status).toBe(503);
  });

  it('tells the rule screen whether its run is on', () => {
    expect(decodeRuleBacktest(ruleDocument('gold-dip')).runStatus).toBe('running');
    expect(decodeRuleBacktest(ruleDocument('silver-rsi')).runStatus).toBeNull();
  });
});

describe('the form', () => {
  const defaults = decodeSwitchOnDefaults(ruleSwitchOnDocument('gold-dip'));

  it('is no longer a demo when it signs', () => {
    const html = renderToStaticMarkup(
      <SwitchOnForm
        defaults={defaults}
        strategyName="Buy gold on 2% falls"
        previewPath={rulesSwitchOnPath('gold-dip')}
        signPath={rulesSwitchOnPath('gold-dip')}
      />,
    );
    expect(html).not.toContain('Demo screen');
    expect(html).toContain('Slide to switch on');
  });

  it('still says it is a demo where nothing signs yet (the strategy route)', () => {
    const html = renderToStaticMarkup(
      <SwitchOnForm defaults={defaults} strategyName="Gold trend" />,
    );
    expect(html).toContain('Demo screen');
  });

  it('offers both choices with "Ask me each time" preselected (D14)', () => {
    const html = renderToStaticMarkup(
      <SwitchOnForm
        defaults={defaults}
        strategyName="x"
        signPath={rulesSwitchOnPath('gold-dip')}
      />,
    );
    const inputs = html.match(/<input[^>]*type="radio"[^>]*>/g) ?? [];
    expect(inputs).toHaveLength(2);
    expect(inputs.find((i) => i.includes('value="confirm_each"'))).toContain('checked');
    expect(inputs.find((i) => i.includes('value="automatic"'))).not.toContain('checked');
    expect(html).toContain('<legend');
    expect(html).toContain('Ask me each time');
    expect(html).toContain('Place trades for me');
    expect(html).toContain('It places paper trades by itself');
    expect(html).toContain('its own exit rule is met');
  });
});

describe('pause and resume on the rule screen', () => {
  it('offers Pause on a running rule and says its stops stay', () => {
    const html = renderToStaticMarkup(<RunControls ruleId="gold-dip" status="running" />);
    expect(html).toContain('Pause');
    expect(html).not.toContain('>Resume<');
    expect(html).toContain('Stops on open trades always stay');
  });

  it('offers Resume on a paused rule', () => {
    const html = renderToStaticMarkup(<RunControls ruleId="gold-dip" status="paused" />);
    expect(html).toContain('Resume');
  });
});
