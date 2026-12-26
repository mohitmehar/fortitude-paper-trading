import { existsSync } from 'node:fs';
import { resolve } from 'node:path';

import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { BacktestResults } from '../components/rules/backtest-results';
import { SavedReadbackSection } from '../components/rules/saved-readback';
import { amberChoice, rulesSwitchOnPath } from '../lib/api/browser';
import { decodeSwitchOnDefaults, decodeSwitchOnPreview } from '../lib/api/decode/marketplace';
import { decodeMyRules, decodeReadback, decodeRuleBacktest } from '../lib/api/decode/rules';
import { switchOnPreview } from '../lib/server/switch-on';
import {
  myRulesDocument,
  READBACK_REFUSED,
  READBACK_WITH_AMBER,
  ruleDocument,
} from '../lib/server/wire/rules';
import { standIn } from '../lib/server/wire';

/**
 * S20–S21: the read-back boundary, the refusal that cannot be worked around,
 * and the results split by case.
 *
 * **What is no longer tested here, on purpose.** This file used to exercise
 * `lib/server/readback.ts`, a parser in the web app that read English into
 * `rules_spec.v1` - the vocabulary, Q25's hole, the tip-request refusal, the
 * lot. It was a second implementation of spec 08, and `packages/rules-py` is
 * the first. It is deleted, and with it the twenty cases that tested it.
 * Parsing is the api's, and the api says so with a 503.
 *
 * What is tested instead is the part that is ours: that the boundary reads
 * `rule_readback.v1` correctly, and that a refusal reaches the screen as a
 * refusal.
 */

const rule = (id: string) => decodeRuleBacktest(ruleDocument(id));

describe('the read-back boundary (P2)', () => {
  it('reads a case, its lines and the amber values he did not state', () => {
    const answer = decodeReadback(READBACK_WITH_AMBER);
    expect(answer.instrument).toBe('Gold');
    expect(answer.cases).toHaveLength(1);
    const kinds = answer.cases[0]!.lines.map((l) => l.kind);
    expect(kinds).toContain('when');
    expect(kinds).toContain('stop');
    expect(kinds).toContain('time_exit');
    const amber = answer.cases[0]!.lines.filter((l) => l.amber).map((l) => l.valueRef);
    expect(amber).toEqual(['case-1.stop']);
    expect(answer.canConfirm).toBe(false);
  });

  it('keeps Q25’s hole as an unsupported part with its reason code', () => {
    const answer = decodeReadback(READBACK_WITH_AMBER);
    const part = answer.unsupported.find((p) => p.reason === 'TIME_OR_SESSION_NOT_YET');
    expect(part).toBeDefined();
    expect(part!.quote.toLowerCase()).toContain('monday');
    expect(part!.needsAck).toBe(true);
    // The supported half of the message still reads back beside it.
    expect(answer.cases).toHaveLength(1);
  });

  it('carries the summary of what rules can say, for the refusal card', () => {
    expect(decodeReadback(READBACK_WITH_AMBER).supportedSummary).toContain('up to 3 conditions');
  });
});

describe('a rule without a stop is never runnable (rule 2)', () => {
  it('arrives with no cases, no confirm, and the api’s own sentence', () => {
    const answer = decodeReadback(READBACK_REFUSED);
    expect(answer.canConfirm).toBe(false);
    expect(answer.cases).toEqual([]);
    expect(answer.refusal?.reason).toBe('NO_STOP_POSSIBLE');
    expect(answer.refusal?.message).toBe(
      'Every rule needs a stop, so this one cannot be made runnable.',
    );
    // No nearest rule is offered, because there is no rule without a stop.
    expect(answer.unsupported[0]?.nearest).toBeNull();
  });
});

describe('rule writing is unavailable, and says so (Q13)', () => {
  it('refuses the read-back with 503 and the api’s sentence, never a stand-in', () => {
    const result = standIn('POST', '/v1/rules/readback', new URLSearchParams());
    expect(result?.status).toBe(503);
    expect(result?.body).toEqual({
      detail: 'Rule writing is not available right now. Try again shortly.',
    });
  });

  it('has no parser left in the web app that could answer it instead', () => {
    // `lib/server/readback.ts` is gone. If it comes back, a trader can confirm
    // a rule that nothing parsed, which is the one failure on these screens
    // that costs him money rather than a blank panel.
    expect(existsSync(resolve(__dirname, '..', 'lib', 'server', 'readback.ts'))).toBe(false);
  });
});

describe('results by case (S21, P3)', () => {
  it('keeps worst month, deepest fall, then return, in every block', () => {
    const html = renderToStaticMarkup(<BacktestResults result={rule('gold-dip')} />);
    const worst = html.indexOf('Worst month');
    const fall = html.indexOf('Deepest fall');
    const net = html.indexOf('Return after fees');
    expect(worst).toBeLessThan(fall);
    expect(fall).toBeLessThan(net);
    // The whole rule is read before any single case.
    expect(html.indexOf('The whole rule')).toBeLessThan(html.indexOf('Each case on its own'));
  });

  it('turns the api’s integer paise into the strings MoneyText renders', () => {
    const result = rule('gold-dip');
    expect(result.whole?.worstMonthPaise).toBe('-168000');
    expect(result.whole?.returnPaise).toBe('291000');
    expect(renderToStaticMarkup(<BacktestResults result={result} />)).toContain('₹1,680');
  });

  it('says the win rate in counts, which is how the api words it', () => {
    expect(rule('gold-dip').whole?.winRate).toBe('19 of 34 trades made money');
    expect(renderToStaticMarkup(<BacktestResults result={rule('gold-dip')} />)).toContain(
      'trades made money',
    );
  });

  it('says "Too few trades to judge" on a case under 10 trades', () => {
    const result = rule('gold-dip');
    expect(result.cases.some((c) => c.tooFewTrades)).toBe(true);
    expect(renderToStaticMarkup(<BacktestResults result={result} />)).toContain(
      'Too few trades to judge',
    );
  });

  it('hides Run on paper when the gate did not pass, and names the reason', () => {
    const html = renderToStaticMarkup(<BacktestResults result={rule('silver-rsi')} />);
    // The section keeps its heading; what goes is the way through to the slide.
    expect(html).not.toMatch(/href="\/rules\/[^"]+\/run"/);
    expect(html).toContain('Not enough trades (19 of 30)');
  });

  it('offers Run on paper, confirm-each with automatic locked, when the gate passed', () => {
    const html = renderToStaticMarkup(<BacktestResults result={rule('gold-high')} />);
    expect(html).toMatch(/href="\/rules\/gold-high\/run"/);
    expect(html).toContain('Ask me each time');
    expect(html).toContain('Place trades for me');
  });

  it('reads a saved rule back case by case, with nothing amber and no confirm', () => {
    const result = rule('gold-dip');
    expect(result.readback).not.toBeNull();
    const html = renderToStaticMarkup(
      <SavedReadbackSection readback={result.readback!} heading={<h2>How I read it</h2>} />,
    );
    expect(html).toContain('Case 1');
    expect(html).toContain('Buy gold on a 2% fall');
    expect(html).toContain('Stop 2% below entry');
    expect(html).toMatch(/aria-current="true"[^>]*>Daily</);
    expect(html).not.toContain('<button');
  });

  it('decodes a saved rule with no read-back as null, not an empty card', () => {
    expect(rule('silver-rsi').readback).toBeNull();
  });

  it('shows no figures at all for a rule that was never backtested', () => {
    const result = rule('oil-20-day-high');
    expect(result.whole).toBeNull();
    expect(result.cases).toEqual([]);
    const html = renderToStaticMarkup(<BacktestResults result={result} />);
    expect(html).toContain('Run the backtest and safety check first.');
    // Not a row of zeros: "₹0 return" would read as a rule that made nothing.
    expect(html).not.toContain('Return after fees');
  });

  it('refuses to switch a failed rule on, at the endpoint as well as the screen', () => {
    const blocked = switchOnPreview('silver-rsi', {});
    expect(blocked.ok).toBe(false);
    if (blocked.ok) return;
    expect(blocked.status).toBe(409);
    // The api's own wording for a failed gate (`rules.get_rule`), not ours.
    expect(blocked.error).toContain('Did not pass.');
  });

  it('offers the same switch-on step for a rule that passed, with the choice he made', () => {
    const allowed = switchOnPreview('gold-dip', { approval: 'automatic' });
    expect(allowed.ok).toBe(true);
    if (!allowed.ok) return;
    expect(allowed.preview.instrument).toBe('Gold');
    expect(allowed.preview.approval).toBe('automatic');
  });

  it('shows the version diff in words, and which version is running', () => {
    const result = rule('gold-dip');
    const html = renderToStaticMarkup(<BacktestResults result={result} />);
    expect(html).toContain('Stop 1.5% below entry -&gt; Stop 2% below entry');
    expect(html).toContain('Running');
    expect(result.versions[0]!.running).toBe(true);
  });
});

describe('the list of rules he has written (S20)', () => {
  const rules = () => decodeMyRules(myRulesDocument());

  it('reads every row, each with its newest version and that version’s gate', () => {
    const rows = rules();
    expect(rows.map((r) => r.ruleId)).toEqual([
      'gold-dip',
      'silver-rsi',
      'oil-20-day-high',
      'gold-high',
    ]);
    const dip = rows[0]!;
    expect(dip.name).toBe('Buy gold on 2% falls');
    expect(dip.instrument).toBe('Gold');
    expect(dip.version).toBe(2);
    expect(dip.gateStatus).toBe('passed');
    expect(dip.running).toBe(true);
    // Already on, so not offered again: one rule, one run.
    expect(dip.canRunOnPaper).toBe(false);
    expect(rows[3]!.canRunOnPaper).toBe(true);
  });

  it('carries the server’s own reason a rule cannot run, and never invents one', () => {
    const rows = rules();
    const failed = rows.find((r) => r.ruleId === 'silver-rsi')!;
    expect(failed.canRunOnPaper).toBe(false);
    expect(failed.runBlockReason).toContain('Did not pass.');
    const untested = rows.find((r) => r.ruleId === 'oil-20-day-high')!;
    expect(untested.gateStatus).toBe('not_run');
    expect(untested.runBlockReason).toBe('Run the backtest and safety check first.');
    // A rule that passed and is not running has nothing to say about why not.
    expect(rows[0]!.runBlockReason).toBeUndefined();
  });

  it('says how many cases, which bars and whether a run is on, and reads absence as unknown', () => {
    const rows = rules();
    expect(rows[0]!.cases).toBe(2);
    expect(rows[0]!.timeframe).toBe('daily');
    expect(rows[0]!.runStatus).toBe('running');
    const untested = rows.find((r) => r.ruleId === 'oil-20-day-high')!;
    expect(untested.cases).toBeNull();
    expect(untested.runStatus).toBeNull();
    // An older api build that sends none of the three.
    const [old] = decodeMyRules({
      rules: [
        {
          rule_id: 'r',
          name: 'n',
          instrument: 'Gold',
          version: 1,
          created_at: '2026-11-04T11:08:00+05:30',
          gate_status: 'passed',
          running: false,
          can_run_on_paper: true,
        },
      ],
    });
    expect([old!.cases, old!.timeframe, old!.runStatus]).toEqual([null, null, null]);
  });

  it('agrees with the rule’s own screen about the gate', () => {
    for (const row of rules()) {
      expect(row.gateStatus).toBe(rule(row.ruleId).gateStatus);
    }
  });

  it('is served at GET /v1/rules', () => {
    const result = standIn('GET', '/v1/rules', new URLSearchParams());
    expect(result?.status).toBe(200);
    expect(decodeMyRules(result?.body)).toHaveLength(4);
  });
});

describe('run on paper, for one of his own rules (P3)', () => {
  it('answers the same switch-on shape a strategy does, keyed by rule id', () => {
    const result = standIn('GET', '/v1/rules/gold-dip/switch-on', new URLSearchParams());
    expect(result?.status).toBe(200);
    const defaults = decodeSwitchOnDefaults(result?.body);
    expect(defaults.slug).toBe('gold-dip');
    expect(defaults.instrument).toBe('Gold');
    expect(defaults.budgetPaise).toBe('1000000');
    expect(defaults.perTradeCapPaise).toBe('20000');
    // D14: the same two choices, wherever the signal came from.
    expect(defaults.automaticUnlocked).toBe(true);
  });

  it('is not found for a rule that is not his', () => {
    expect(standIn('GET', '/v1/rules/nothing/switch-on', new URLSearchParams())?.status).toBe(404);
  });

  it('re-prices at the rule’s own route, not the marketplace’s', () => {
    expect(rulesSwitchOnPath('gold-dip')).toBe('/api/v1/rules/gold-dip/switch-on');
    const result = standIn('POST', '/v1/rules/gold-dip/switch-on', new URLSearchParams(), {
      budgetRupees: '5000',
      approval: 'automatic',
    });
    expect(result?.status).toBe(200);
    const preview = decodeSwitchOnPreview(result?.body);
    expect(preview.budgetPaise).toBe('500000');
    // 2% of ₹5,000. Worked out by the server from the rupees he typed.
    expect(preview.perTradeCapPaise).toBe('10000');
    expect(preview.approval).toBe('automatic');
  });

  it('refuses a rule that did not pass, at the rule’s route too', () => {
    const result = standIn('POST', '/v1/rules/silver-rsi/switch-on', new URLSearchParams(), {
      budgetRupees: '5000',
    });
    expect(result?.status).toBe(409);
  });
});

describe('confirming a rule sends his words and what he settled (rule 3)', () => {
  it('splits a line’s valueRef into the case and the field the server edits', () => {
    expect(amberChoice('case-1.stop')).toEqual({ caseId: 'case-1', field: 'stop' });
    // A condition line covers the whole condition, so the field has dots in it.
    expect(amberChoice('case-1.entry.0')).toEqual({ caseId: 'case-1', field: 'entry.0' });
    expect(amberChoice('case-2.signal_exit.1')).toEqual({
      caseId: 'case-2',
      field: 'signal_exit.1',
    });
  });

  it('reads the amber refs on a real read-back into choices the server takes', () => {
    const answer = decodeReadback(READBACK_WITH_AMBER);
    const choices = answer.cases
      .flatMap((c) => c.lines)
      .filter((l) => l.amber)
      .map((l) => amberChoice(l.valueRef));
    expect(choices).toEqual([{ caseId: 'case-1', field: 'stop' }]);
  });

  it('refuses the save with the api’s own sentence while nothing can read a rule back', () => {
    // Saving is the confirm of a read-back, and the read-back answers 503 in
    // this build, so a stand-in that saved would hand him a version he never saw.
    const result = standIn('POST', '/v1/rules', new URLSearchParams(), { text: 'buy gold' });
    expect(result?.status).toBe(503);
    expect(result?.body).toEqual({
      detail: 'Rule writing is not available right now. Try again shortly.',
    });
  });
});
