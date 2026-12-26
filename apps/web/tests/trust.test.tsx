import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

// The reset control refreshes the page after a confirmed reset; there is no app router here.
vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

import { AlertsCentre } from '../components/trust/alerts-centre';
import { ClarityPrompt } from '../components/trust/clarity-prompt';
import { LimitsView } from '../components/trust/limits-view';
import { SettingsView } from '../components/trust/settings-view';
import { WhyTrace } from '../components/trust/why-trace';
import {
  decodeAccessLog,
  decodeAlerts,
  decodeExport,
  decodeLimits,
  decodeMeSettings,
  decodePaperAccount,
  decodeTradingStatus,
  decodeWhy,
} from '../lib/api/decode/trust';
import { WireError } from '../lib/api/wire';
import { limitMeters } from '../lib/server/limits-meters';
import { TRADES_COLUMNS, TRADES_MAX_ROWS } from '../lib/export-columns';
import { habitProfile } from '../lib/fixtures/habit';
import {
  accessLogDocument,
  alertsDocument,
  exportDocument,
  limitsDocument,
  meSettingsDocument,
  paperAccountDocument,
  tradingStatusDocument,
  whyDocument,
} from '../lib/server/wire/trust';
import { DEFAULT_QUIET_HOURS, TRACE_SECTION_TITLES, matchesFilter } from '../lib/wire/trust';

/**
 * S27–S32: limits and autonomy, the order trace, the alerts centre, settings.
 *
 * Every case here goes through the **decoder**, from the api's own shape -
 * snake_case keys, rupees as integer paise numbers - rather than from a
 * camelCase fixture. So the boundary is under test as well as the screens, and
 * a renamed wire field fails here rather than rendering `undefined` in front of
 * a trader.
 *
 * Most of what is tested is what these four screens will *not* do, because they
 * are the ones a push notification lands on: widen a limit, loosen a guard,
 * approve a card, or promise that anything was deleted.
 */

const limits = () => decodeLimits(limitsDocument());
const alerts = () => decodeAlerts(alertsDocument(50));
const why = (ref: string) => decodeWhy(whyDocument(ref));
const settings = () => ({
  me: decodeMeSettings(meSettingsDocument()),
  accessLog: decodeAccessLog(accessLogDocument()),
  paperAccount: decodePaperAccount(paperAccountDocument()),
  exportInfo: decodeExport(exportDocument()),
  habitProfile: habitProfile(),
  exportColumns: TRADES_COLUMNS,
  exportMaxRows: TRADES_MAX_ROWS,
});

describe('the boundary itself', () => {
  it('turns the api’s integer paise into the Paise string the screens take', () => {
    const first = limits().accountLimits[0];
    expect(first.paise).toBe('50000');
    expect(typeof first.paise).toBe('string');
  });

  it('refuses a rupee figure that is not a whole number of paise', () => {
    expect(() =>
      decodeLimits({
        ...(limitsDocument() as object),
        account_limits: [{ label: 'x', note: '', tightenable: true, paise: 1.5 }],
      }),
    ).toThrow(WireError);
  });

  it('names the field when the api sends something else, rather than rendering a blank', () => {
    let caught: unknown;
    try {
      decodeWhy({ order_id: 'FT-1', cause_recorded: 'yes', mode: 'rules', sections: [] });
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(WireError);
    expect((caught as WireError).path).toBe('why.cause_recorded');
  });

  it('renames the api’s quiet-hours window once, at the boundary', () => {
    // `start`/`end` on the wire, `from`/`to` on the screen.
    expect(decodeMeSettings(meSettingsDocument()).quietHours).toEqual({
      from: '23:00',
      to: '07:00',
    });
  });

  it('never lets a feed name through a server string (rule 9)', () => {
    const decoded = decodeLimits({
      ...(limitsDocument() as object),
      tighten_only_note: 'Priced from Delta Exchange India.',
    });
    expect(decoded.tightenOnlyNote).toBe('Priced from live prices.');
    expect(decoded.tightenOnlyNote).not.toMatch(/delta/i);
  });
});

describe('limits and autonomy (S27)', () => {
  it('offers tightening only: no slide, and nothing that raises a limit', () => {
    const html = renderToStaticMarkup(<LimitsView data={limits()} />);
    expect(html).not.toMatch(/raise this|increase this|widen/i);
    expect(html).toContain('Loosening one is not available in the beta');
    // A push opens this screen, so it carries no approval slide (rule 15).
    expect(html).not.toMatch(/slide to/i);
    // The range tops out at the limit he has now (₹500 a trade): it cannot go looser.
    expect(html).toMatch(/type="range"[^>]*min="100"[^>]*max="500"/);
    expect(html).toContain('Move the limit down first');
    // The four the api takes, and none it does not.
    expect(html).toContain('Most I’ll lose on one trade');
    expect(html).not.toContain('<option value="leverage"');
    for (const internal of ['fresh signature', 'per owner', 'Not signed', 'only reads']) {
      expect(html).not.toContain(internal);
    }
    expect(html).toContain('Standard limits');
  });

  it('meters open risk against today’s room and the biggest trade against one trade’s limit', () => {
    const data = limits();
    // ₹1,250 a day with ₹250 lost leaves ₹1,000; ₹600 at risk is 60% of it.
    const meters = limitMeters(data, {
      atRiskPaise: '60000',
      lossesAtStopPaise: ['49100', '10900'],
    });
    expect(meters.openRisk).toEqual({
      pct: 60,
      left: '40000',
      paise: '60000',
      roomPaise: '100000',
    });
    expect(meters.biggestTrade).toEqual({ pct: 98, left: '900', paise: '49100' });
    const html = renderToStaticMarkup(<LimitsView data={data} meters={meters} />);
    expect(html).toContain('If every stop hit:');
    expect(html).toContain('biggest open trade, at its stop');
    // An unknown loss on any position means no figure at all, not a guess.
    const unknown = limitMeters(data, { atRiskPaise: null, lossesAtStopPaise: [null] });
    expect(unknown.openRisk).toBeUndefined();
    expect(unknown.biggestTrade).toBeUndefined();
    expect(limitMeters(data, null).openRisk).toBeUndefined();
  });

  it('says when he tightened them, in plain words', () => {
    const data = decodeLimits({
      ...(limitsDocument() as object),
      tightened_at: '2026-11-19T13:10:00+00:00',
    });
    const html = renderToStaticMarkup(<LimitsView data={data} />);
    expect(html).toContain('You tightened them Thu 19 Nov, 6:40');
  });

  it('meters today against each limit, worked out on the server', () => {
    const data = limits();
    const meters = limitMeters(data);
    // ₹250 of a ₹1,250 day is 20%, ₹1,000 left; 3 of 3 open is full; 2 of 5 trades.
    expect(meters.day).toEqual({ pct: 20, left: '100000' });
    expect(meters.open).toEqual({ pct: 100, left: '0' });
    expect(meters.trades).toEqual({ pct: 40, left: '3' });
    expect(meters.total).toEqual({ pct: 0, left: '375000' });
    const html = renderToStaticMarkup(<LimitsView data={data} meters={meters} />);
    expect(html).toContain('of room left today');
    expect(html).toContain('Full. A new entry would be blocked.');
    expect(html).toContain('3 left today.');
  });

  it('draws no meter it has no figure for', () => {
    const { today: _today, ...older } = limitsDocument() as Record<string, unknown>;
    void _today;
    const data = decodeLimits(older);
    expect(limitMeters(data)).toEqual({});
    const html = renderToStaticMarkup(<LimitsView data={data} meters={limitMeters(data)} />);
    expect(html).not.toContain('of room left today');
    expect(html).not.toContain('lost today');
  });

  it('gives a revenge guard no control at all (principle 15)', () => {
    const data = limits();
    // The type has no field that loosens one, and the copy says so.
    for (const guard of data.guards) expect(Object.keys(guard)).not.toContain('enabled');
    expect(renderToStaticMarkup(<LimitsView data={data} />)).toContain('can’t be loosened');
  });

  it('shows the paused state: which limit, and when it lifts', () => {
    const data = limits();
    expect(data.pausedBanner?.until).toContain('5:30');
    const html = renderToStaticMarkup(<LimitsView data={data} />);
    expect(html).toContain('reached its daily loss limit');
    expect(html).toContain('Paused');
    expect(html).toContain('keep their stops');
  });

  it('reads an open-ended pause without printing "null"', () => {
    // The kill switch has no end, so `limits.py` sends `until: null`.
    const data = decodeLimits({
      ...(limitsDocument() as object),
      paused_banner: { reason: 'Trading is paused by Fortitude', until: null },
      runs: [],
    });
    expect(data.pausedBanner?.until).toBeNull();
    const html = renderToStaticMarkup(<LimitsView data={data} />);
    expect(html).toContain('Trading is paused by Fortitude');
    expect(html).not.toContain('It starts again');
    expect(html).not.toMatch(/\bnull\b/);
  });

  it('shows how each run trades, as he chose it, with nothing to earn (D14)', () => {
    const html = renderToStaticMarkup(<LimitsView data={limits()} />);
    expect(html).toContain('Asks you each time');
    expect(html).toContain('Places trades for you');
    expect(html).toContain('Something places trades for you.');
    expect(html).not.toMatch(/confirmed trades|earn|climbed/);
  });

  it('reads his choice and the run’s own lines, and refuses an automatic agent (D8)', () => {
    const [gold, dip] = limits().runs;
    expect(gold?.approval).toBe('confirm_each');
    expect(dip?.approval).toBe('automatic');
    expect(dip?.lastSignal?.line).toBe('Buy signal. The trade was placed.');
    expect(dip?.waiting).toBeUndefined();
    const agent = limits().runs.find((r) => r.kind === 'agent');
    expect(agent?.checkLine).toBeUndefined();

    const doc = limitsDocument() as { runs: Record<string, unknown>[] };
    const runs = doc.runs.map((r) => (r.kind === 'agent' ? { ...r, approval: 'automatic' } : r));
    expect(() => decodeLimits({ ...doc, runs })).toThrow();
  });

  it('reads an older api that sends none of the new lines', () => {
    const doc = limitsDocument() as { runs: Record<string, unknown>[] };
    const runs = doc.runs.map((r) => {
      const { mode_label: _m, check_line: _c, ends_at: _e, last_signal: _l, ...old } = r;
      return old;
    });
    const data = decodeLimits({ ...doc, runs });
    expect(data.runs[0]?.checkLine).toBeUndefined();
    expect(renderToStaticMarkup(<LimitsView data={data} />)).toContain('Asks you each time');
  });

  it('says the agent never changes mode, however many he confirms (Q18)', () => {
    const agent = limits().runs.find((run) => run.kind === 'agent');
    expect(agent?.approval).toBe('confirm_each');
    // `limits.py` sends no `automatic_available` for an agent run at all, so
    // the decoder must read that absence as false rather than as undefined.
    expect(agent?.automaticAvailable).toBe(false);
    expect(agent?.approvalNote).toContain('for the whole beta');
    expect(renderToStaticMarkup(<LimitsView data={limits()} />)).toContain(
      'however many you have confirmed',
    );
  });

  it('counts the cards he missed, per run', () => {
    const html = renderToStaticMarkup(<LimitsView data={limits()} />);
    expect(html).toContain('expired before you saw');
    expect(limits().runs.some((run) => run.missedCards > 0)).toBe(true);
  });
});

describe('"Why did this happen" (S28, C1)', () => {
  it('has all seven sections, in spec 06’s order', () => {
    for (const ref of ['FT-1124-0047', 'FT-1209-0031']) {
      expect(why(ref).sections.map((s) => s.title)).toEqual([...TRACE_SECTION_TITLES]);
    }
  });

  it('renders them in that order on the page too', () => {
    const html = renderToStaticMarkup(<WhyTrace trace={why('FT-1124-0047')} />);
    const at = (text: string) => html.indexOf(`aria-label="${text}"`);
    for (let i = 1; i < TRACE_SECTION_TITLES.length; i += 1) {
      expect(at(TRACE_SECTION_TITLES[i - 1])).toBeLessThan(at(TRACE_SECTION_TITLES[i]));
    }
  });

  it('shows one line per check, each with its own number (spec 06, discuss 1)', () => {
    const checks = why('FT-1124-0047').sections.find((s) => s.title === 'Risk checks');
    // `build_trace` folds the eight checks into sentences, one per check per
    // phase, with the number already in the line.
    expect(checks!.lines.filter((line) => line.startsWith('Check '))).toHaveLength(10);
    for (let n = 1; n <= 8; n += 1) {
      expect(checks!.lines.some((line) => line.startsWith(`Check ${n} `))).toBe(true);
    }
    expect(renderToStaticMarkup(<WhyTrace trace={why('FT-1124-0047')} />)).toContain(
      'Margin spare 24%',
    );
  });

  it('names the cause, and shows the stop and target order ids', () => {
    const html = renderToStaticMarkup(<WhyTrace trace={why('FT-1124-0047')} />);
    expect(html).toContain('One of your rules');
    expect(html).toContain('FT-1124-0047-S');
    expect(html).toContain('FT-1124-0047-T');
  });

  it('shows the nudge he was given, which the api puts with the orders', () => {
    const html = renderToStaticMarkup(<WhyTrace trace={why('FT-1124-0047')} />);
    expect(html).toContain('third silver trade today');
  });

  it('renders the one figure it is sent as paise through MoneyText', () => {
    const trace = why('FT-1124-0047');
    expect(trace.resultPaise).toBe('-20000');
    expect(renderToStaticMarkup(<WhyTrace trace={trace} />)).toContain('−₹200');
  });

  it('still loads when the cause was never recorded', () => {
    const trace = why('FT-1210-0004');
    expect(trace.causeRecorded).toBe(false);
    expect(trace.resultPaise).toBeNull();
    const html = renderToStaticMarkup(<WhyTrace trace={trace} />);
    expect(html).toContain('was not recorded');
    expect(html).toContain('aria-label="Result"');
  });

  it('says plainly that no sentence on it was worded by the assistant', () => {
    const html = renderToStaticMarkup(<WhyTrace trace={why('FT-1209-0031')} />);
    expect(html).toContain('Nothing on this page was worded by the assistant');
    // No amber, no slide: it is a record, and a push can open it (rule 15).
    expect(html).not.toContain('Tap to confirm');
    expect(html).not.toContain('Slide to');
  });

  it('has nothing to show for an order that is not his', () => {
    expect(whyDocument('FT-9999-0001')).toBeUndefined();
  });
});

describe('the alerts centre (S29-S30, N1, N2)', () => {
  it('never holds a critical alert, whatever the hour', () => {
    const stop = alerts().rows.find((row) => row.kind === 'stop_or_target_hit');
    expect(stop?.severity).toBe('critical');
    expect(stop?.at).toContain('04:12');
    expect(stop?.held).toBe(false);
  });

  it('files an approval that expired in quiet hours under Missed, as a view over the rows', () => {
    // There is no `filter` on the wire (section 10): the tabs are decided here.
    const rows = alerts().rows;
    const missed = rows.filter((row) => matchesFilter(row, 'missed'));
    expect(missed.length).toBeGreaterThan(0);
    expect(missed.every((row) => row.held && row.kind === 'card_needs_approval')).toBe(true);
    expect(alerts().heldNote).toContain('held during quiet hours');
  });

  it('filters to the ones that need him without asking the server again', () => {
    const rows = alerts().rows;
    const needs = rows.filter((row) => matchesFilter(row, 'needs_action'));
    expect(needs.every((row) => row.kind === 'card_needs_approval' && !row.read)).toBe(true);
    // Every tab is drawn from the one response, so a count cannot disagree
    // with its list.
    const html = renderToStaticMarkup(
      <AlertsCentre data={alerts()} quietHours={DEFAULT_QUIET_HOURS} filter="needs_action" />,
    );
    expect(html).toContain('Needs you');
    expect(html).toContain('A trade is waiting for you');
    expect(html).not.toContain('The US market is closing');
  });

  it('treats a strategy asking him as needing him, and its own exit as a trade', () => {
    const [row] = alerts().rows;
    const ask = { ...row!, kind: 'strategy_signal', read: false };
    expect(matchesFilter(ask, 'needs_action')).toBe(true);
    expect(matchesFilter({ ...ask, read: true }, 'needs_action')).toBe(false);
    expect(matchesFilter({ ...ask, kind: 'strategy_exit' }, 'trades')).toBe(true);
  });

  it('marks unread rows and counts them for the bell', () => {
    const data = alerts();
    expect(data.unread).toBe(data.rows.filter((row) => !row.read).length);
    const html = renderToStaticMarkup(
      <AlertsCentre data={data} quietHours={DEFAULT_QUIET_HOURS} filter="all" />,
    );
    expect(html).toContain('aria-label="Unread"');
  });

  it('opens cards and orders but approves nothing (rule 15)', () => {
    const html = renderToStaticMarkup(
      <AlertsCentre data={alerts()} quietHours={DEFAULT_QUIET_HOURS} filter="all" />,
    );
    expect(html).toContain('Open it');
    expect(html).not.toContain('Slide to');
  });

  it('gives the mandate-renewal alert no link, because signing is not a tap away', () => {
    const renewal = alerts().rows.find((row) => row.kind === 'mandate_expiring');
    expect(renewal?.href).toBeUndefined();
    expect(renewal?.body).toContain('Nothing can be signed from an alert');
  });

  it('carries the quiet-hours window and says what it changes', () => {
    const html = renderToStaticMarkup(
      <AlertsCentre data={alerts()} quietHours={DEFAULT_QUIET_HOURS} filter="all" />,
    );
    expect(html).toContain('it expires if you are asleep');
  });
});

describe('settings (S32)', () => {
  it('is four calls, and each one lands in its own place on the screen', () => {
    const data = settings();
    expect(data.me.paperAccount?.startingPaise).toBe('2500000');
    expect(data.paperAccount.defaultRiskPaise).toBe('50000');
    expect(data.accessLog.length).toBeGreaterThan(0);
    expect(data.exportInfo.taxNote).toContain('does not work out tax');
  });

  it('asks the server what starting again does before the slide appears', () => {
    const html = renderToStaticMarkup(<SettingsView {...settings()} />);
    expect(html).toContain('See what starting again with');
    expect(html).toContain('Nothing changes until you slide.');
    // Two steps stay two: no slide until the server has answered the preview.
    expect(html).not.toContain('Slide to start again');
  });

  it('offers the design’s presets and the largest amount the api allows, nothing invented', () => {
    const allowed = settings().me.paperAccount!.allowed;
    expect(allowed.minPaise).toBe('1000000');
    expect(allowed.maxPaise).toBe('100000000');
    const html = renderToStaticMarkup(<SettingsView {...settings()} />);
    for (const preset of ['₹10,000', '₹25,000', '₹1,00,000', '₹10,00,000', 'Custom']) {
      expect(html).toContain(preset);
    }
    expect(html).toContain('aria-label="Starting amount"');
  });

  it('says plainly how often he has started again', () => {
    const html = renderToStaticMarkup(<SettingsView {...settings()} />);
    expect(html).toContain('Times you started again');
    expect(html).not.toContain('Reset before');
  });

  it('has a real feedback form, not a "coming soon"', () => {
    const html = renderToStaticMarkup(<SettingsView {...settings()} />);
    expect(html).toContain('What worked, what didn’t, what confused you');
    expect(html).toContain('You can email me about this');
    expect(html).not.toContain('Sending feedback from inside the app');
  });

  it('clears the habit profile without promising anything was deleted', () => {
    const data = settings();
    const html = renderToStaticMarkup(<SettingsView {...data} />);
    expect(html).toContain('Clear my habit profile');
    expect(data.habitProfile.clearNote).toContain('stops the counting');
    expect(data.habitProfile.clearNote).toContain('Your trades stay as they are');
    // trade_pattern_tags has a cleared_at column and no DELETE grant, so this
    // copy must never say "delete", "erase" or "remove for good".
    const text = `${html} ${data.habitProfile.clearNote} ${data.habitProfile.clearedNote}`;
    expect(text).not.toMatch(/\b(delete|deleted|erase|erased|wipe|wiped)\b/i);
  });

  it('shows the access log, including our own reads', () => {
    const data = settings();
    expect(data.accessLog.some((row) => row.who !== 'You')).toBe(true);
    const html = renderToStaticMarkup(<SettingsView {...data} />);
    expect(html).toContain('Looked at your open positions');
    expect(html).toContain('Every read is logged, including ours');
  });

  it('carries the tax note above the export in the api’s own words', () => {
    const note = settings().exportInfo.taxNote;
    expect(note).toContain('does not work out tax');
    expect(note).toContain('paper trades');
    expect(note).toContain('accountant');
    expect(renderToStaticMarkup(<SettingsView {...settings()} />)).toContain(note);
  });

  it('names the export columns, with account_type among them', () => {
    expect(TRADES_COLUMNS).toContain('account_type');
    expect(TRADES_COLUMNS).toContain('net_result_inr');
    expect(TRADES_MAX_ROWS).toBe(5000);
  });

  it('renders without an account, rather than throwing on a null', () => {
    const data = settings();
    const html = renderToStaticMarkup(
      <SettingsView {...data} me={{ ...data.me, paperAccount: null, decide: null }} />,
    );
    expect(html).toContain('do not have a paper account yet');
    expect(html).toContain('have not answered that yet');
  });

  it('widens nothing and signs nothing (rule 15)', () => {
    const html = renderToStaticMarkup(<SettingsView {...settings()} />);
    expect(html).not.toContain('Slide to');
    expect(html).toContain('their own screen');
  });
});

describe('the paused banner (Z1)', () => {
  it('reads the api’s own wording rather than a flag plus our paraphrase', () => {
    const status = decodeTradingStatus({
      paused: true,
      banner: 'Trading is paused by Fortitude',
      message: 'Paused while we check something. Your stops are still in place.',
    });
    expect(status.paused).toBe(true);
    expect(status.banner).toContain('paused by Fortitude');
    expect(decodeTradingStatus(tradingStatusDocument()).paused).toBe(false);
  });
});

describe('the clarity signal (Z3)', () => {
  it('asks the one question in the api’s own words, with five taps', () => {
    const html = renderToStaticMarkup(<ClarityPrompt mode="strategy" />);
    expect(html).toContain('Did you understand what would happen?');
    expect(html).toContain('aria-label="1 out of 5, for strategy"');
    expect(html).toContain('aria-label="5 out of 5, for strategy"');
    // Nothing else is asked, and nothing here approves anything.
    expect(html).not.toContain('Slide to');
  });
});
