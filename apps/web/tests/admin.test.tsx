import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { AdminView } from '../components/admin/admin-view';
import { BakeoffTable } from '../components/admin/bakeoff-table';
import { FixHours } from '../components/admin/fix-hours';
import { KillSwitchPanel } from '../components/admin/kill-switch';
import {
  decodeAccessRequests,
  decodeAdminHealth,
  decodeAdminUsers,
  decodeAiCost,
  decodeKillSwitch,
} from '../lib/api/decode/admin';
import { bakeoff, BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO } from '../lib/fixtures/admin';
import { barFor } from '../lib/health-bars';
import {
  accessRequestsDocument,
  adminHealthDocument,
  adminUsersDocument,
  aiCostDocument,
  killStatusDocument,
} from '../lib/server/wire/admin';

/**
 * S33\u2013S34: the admin panel and the bake-off readout.
 *
 * S33 goes through the **decoders**, from the api's own five shapes. What is
 * tested: unprotected positions are the first signal and its bar is zero, a
 * source that does not exist reads as unknown rather than green, the cost view
 * has no field for a stored model output, engaging the kill switch is one tap
 * while releasing it needs a reason, and the readout never turns a
 * three-trader cell into a rate.
 */

const health = () => decodeAdminHealth(adminHealthDocument());
const access = () => decodeAccessRequests(accessRequestsDocument());
const users = () => decodeAdminUsers(adminUsersDocument());
const kill = () => decodeKillSwitch(killStatusDocument());
const cost = () => decodeAiCost(aiCostDocument());
const screen = () => ({
  health: health(),
  access: access(),
  users: users(),
  kill: kill(),
  cost: cost(),
});

describe('admin health (S33, Z1)', () => {
  it('puts unprotected positions first, with a bar of zero', () => {
    const first = health().signals[0];
    expect(first?.key).toBe('unprotected');
    expect(first?.label).toBe('Unprotected positions');
    // The api sends no bar; the thresholds are mirrored in `lib/health-bars`.
    expect(barFor(first!.key)).toBe('Must be 0');
  });

  it('marks a signal outside its bar in words, not only in colour', () => {
    const html = renderToStaticMarkup(<AdminView {...screen()} />);
    expect(html).toContain('outside its bar');
    expect(health().signals.some((signal) => signal.status === 'red')).toBe(true);
  });

  it('never lets a source that does not exist read as green', () => {
    const unknown = health().signals.find((signal) => signal.status === 'unknown');
    expect(unknown).toBeDefined();
    expect(renderToStaticMarkup(<AdminView {...screen()} />)).toContain('no data for this yet');
  });

  it('says a stale feed is refusing new entries (rule 11)', () => {
    const feed = health().signals.find((signal) => signal.paused === true);
    expect(feed?.key).toMatch(/^feed:/);
    expect(renderToStaticMarkup(<AdminView {...screen()} />)).toContain('new entries refused');
  });

  it('shows the paper-fidelity alerts the replay job raises', () => {
    const html = renderToStaticMarkup(<AdminView {...screen()} />);
    expect(html).toContain('Paper fidelity');
    expect(html).toContain('worse than the recorded order book');
  });

  it('tells "never run" apart from "found nothing"', () => {
    const never = decodeAdminHealth({
      ...(adminHealthDocument() as object),
      fidelity_alerts: null,
    });
    expect(never.fidelityAlerts).toBeNull();
    const html = renderToStaticMarkup(<AdminView {...screen()} health={never} />);
    expect(html).toContain('has not run yet');
    expect(html).toContain('not the same as finding no differences');

    const none = decodeAdminHealth({ ...(adminHealthDocument() as object), fidelity_alerts: [] });
    expect(none.fidelityAlerts).toEqual([]);
    expect(renderToStaticMarkup(<AdminView {...screen()} health={none} />)).toContain(
      'No differences over the tolerance',
    );
  });

  it('shows no trader\u2019s text: instrument, size and protected only', () => {
    for (const trader of health().traders) {
      expect(Object.keys(trader).sort()).toEqual([
        'allProtected',
        'id',
        'lastActive',
        'missedCards',
        'name',
        'openPositions',
      ]);
    }
  });

  it('reads a trader who has never been active without printing "null"', () => {
    expect(health().traders.some((trader) => trader.lastActive === null)).toBe(true);
    const html = renderToStaticMarkup(<AdminView {...screen()} />);
    expect(html).toContain('never active');
    expect(html).not.toMatch(/>null</);
  });
});

describe('approvals is two calls (S33, section 10)', () => {
  it('counts approved traders against the beta size without blocking', () => {
    const data = access();
    expect(data.activeTraders).toBeLessThan(data.betaCap);
    const html = renderToStaticMarkup(<AdminView {...screen()} initialTab="approvals" />);
    expect(html).toContain('A counter, not a limit');
    expect(html).toContain(`>${data.activeTraders}<`);
    expect(html).toContain(`>${data.betaCap}<`);
  });

  it('takes who is waiting from the requests route and who is in from the users route', () => {
    const html = renderToStaticMarkup(<AdminView {...screen()} initialTab="approvals" />);
    // A pending request, from /v1/admin/access-requests.
    expect(html).toContain('asha@example.com');
    expect(html).toContain('want to practise sizing properly');
    // A trader, from /v1/admin/users - including a revoked one, which the
    // health panel's trader list does not carry at all.
    expect(html).toContain('trader3@example.com');
    expect(html).toContain('revoked');
    expect(users().some((user) => user.status === 'revoked')).toBe(true);
    expect(health().traders.some((trader) => 'status' in trader)).toBe(false);
  });

  it('renders an empty queue as a sentence, not an empty list', () => {
    const empty = decodeAccessRequests({ requests: [], traders: { active: 0, of: 10 } });
    const html = renderToStaticMarkup(
      <AdminView {...screen()} access={empty} initialTab="approvals" />,
    );
    expect(html).toContain('Nobody is on the waitlist');
  });

  it('shows the code of someone who is in, so it can be sent again', () => {
    const html = renderToStaticMarkup(<AdminView {...screen()} initialTab="approvals" />);
    expect(html).toContain('KX4T-9QMP');
  });

  it('says what revoking does, including that stops stay', () => {
    const html = renderToStaticMarkup(<AdminView {...screen()} initialTab="approvals" />);
    expect(html).toContain('ends every session');
    expect(html).toContain('keep their stops');
  });
});

describe('the global kill switch (S33, Z1)', () => {
  it('engages on a slide, with the reason optional', () => {
    const html = renderToStaticMarkup(<KillSwitchPanel initial={kill()} />);
    expect(html).toContain('Reason (optional)');
    expect(html).toContain('Stop all trading');
    expect(html).toContain('within 2 seconds');
    expect(html).toContain('Stops and targets stay');
    expect(html).toContain('Slide to pause everyone');
  });

  it('needs a reason to release, and starts nothing by itself', () => {
    const engaged = decodeKillSwitch({
      engaged: true,
      reason: 'checking a fill',
      engaged_at: '7 Nov, 15:02',
    });
    const html = renderToStaticMarkup(<KillSwitchPanel initial={engaged} />);
    expect(html).toContain('Trading is paused for everyone');
    expect(html).toContain('Reason given: checking a fill');
    expect(html).toContain('Release it');
    expect(html).toContain('still in place on every open position');
  });

  it('reads an engaged switch with no reason without printing "null"', () => {
    const engaged = decodeKillSwitch({ engaged: true, reason: null, engaged_at: null });
    const html = renderToStaticMarkup(<KillSwitchPanel initial={engaged} />);
    expect(html).toContain('Trading is paused for everyone');
    expect(html).not.toContain('Reason given');
    expect(html).not.toMatch(/>null</);
  });
});

describe('AI cost per trader (S33, D4)', () => {
  it('has no field for a stored model output', () => {
    for (const row of cost().rows) {
      const keys = Object.keys(row).join(' ');
      expect(keys).not.toMatch(/output|reply|text|prompt|completion/i);
      for (const task of row.tasks) {
        expect(Object.keys(task).join(' ')).not.toMatch(/output|reply|prompt|completion/i);
      }
    }
    expect(renderToStaticMarkup(<AdminView {...screen()} initialTab="cost" />)).toContain(
      'never loads what a model wrote',
    );
  });

  it('lets the server decide amber and red, not the screen', () => {
    expect(new Set(cost().rows.map((row) => row.status))).toEqual(
      new Set(['green', 'amber', 'red']),
    );
    const html = renderToStaticMarkup(<AdminView {...screen()} initialTab="cost" />);
    expect(html).toContain('At the cap');
    expect(html).toContain('Near the cap today');
  });

  it('shows this week against the bake-off bar, and says when it is over', () => {
    const data = cost();
    expect(data.withinBar).toBe(false);
    expect(BigInt(data.perActiveTraderWeekPaise!)).toBeGreaterThan(BigInt(data.barPaise));
    const html = renderToStaticMarkup(<AdminView {...screen()} initialTab="cost" />);
    expect(html).toContain('per active trader');
    expect(html).toContain('over the bake-off bar');
  });

  it('gives no per-trader figure when there are no active traders', () => {
    const none = decodeAiCost({
      traders: [],
      daily_cap_paise: 5000,
      totals: {
        week_paise: 0,
        active_traders: 0,
        per_active_trader_week_paise: null,
        bar_paise: 10_000,
        within_bar: null,
      },
    });
    expect(none.perActiveTraderWeekPaise).toBeNull();
    expect(none.withinBar).toBeNull();
    const html = renderToStaticMarkup(<AdminView {...screen()} cost={none} initialTab="cost" />);
    expect(html).toContain('No active traders this week');
  });

  it('splits the cost by task, with the call count', () => {
    const tasks = cost().rows[0]!.tasks.map((task) => task.task);
    expect(tasks).toContain('readback');
    expect(cost().rows[0]!.tasks[0]!.calls).toBeGreaterThan(0);
    expect(renderToStaticMarkup(<AdminView {...screen()} initialTab="cost" />)).toContain('calls');
  });
});

describe('the bake-off readout (S34, Z3)', () => {
  it('has five rows, one per mode, and news is a starting point not a row', () => {
    const data = bakeoff(BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO);
    expect(data.rows.map((row) => row.mode)).toEqual([
      'manual',
      'chart',
      'rules',
      'agent',
      'strategy',
    ]);
    expect(data.startingPoints.map((point) => point.id)).toContain('news');
  });

  it('carries all six signals on every row, each with its bar', () => {
    for (const row of bakeoff(BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO).rows) {
      expect(row.signals.map((signal) => signal.id)).toEqual([
        'repeat_use',
        'completion',
        'clarity',
        'missed_approvals',
        'safety',
        'cost',
      ]);
      for (const signal of row.signals) expect(signal.bar).not.toBe('');
    }
  });

  it('leaves a cell with fewer than three traders as n<3 rather than a rate', () => {
    const data = bakeoff(BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO);
    const cells = data.rows.flatMap((row) => Object.values(row.byStartingPoint));
    expect(cells).toContain('n<3');
    const html = renderToStaticMarkup(<BakeoffTable data={data} />);
    expect(html).toContain('n&lt;3');
  });

  it('flags a mode that failed two or more bars, as information', () => {
    const data = bakeoff(BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO);
    const rules = data.rows.find((row) => row.mode === 'rules');
    expect(rules?.signals.filter((signal) => signal.passes === false).length).toBeGreaterThan(1);
    expect(rules?.flag).toContain('Failed three bars');
    const html = renderToStaticMarkup(<BakeoffTable data={data} />);
    expect(html).toContain('Flagged');
    expect(html).toContain('nothing is dropped on it');
  });

  it('says when the hours to fix were never typed in', () => {
    const data = bakeoff(BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO);
    expect(data.rows.some((row) => row.fixHours === null)).toBe(true);
    expect(renderToStaticMarkup(<BakeoffTable data={data} />)).toContain(
      'Hours to fix: not entered',
    );
  });

  it('warns about events that arrived without a starting point', () => {
    const data = bakeoff(BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO);
    expect(data.warnings[0]).toContain('without a starting point');
    expect(renderToStaticMarkup(<BakeoffTable data={data} />)).toContain('counted under');
  });

  it('answers for whatever range it is given', () => {
    expect(bakeoff('2026-12-01', '2026-12-14').from).toBe('2026-12-01');
    expect(bakeoff('2026-12-01', '2026-12-14').to).toBe('2026-12-14');
  });
});

describe('hours to fix (S34, the one figure not from events)', () => {
  it('is a real input per mode, pre-filled when it was entered', () => {
    const html = renderToStaticMarkup(<FixHours mode="manual" hours={3} />);
    expect(html).toContain('<label for="fix-hours-manual"');
    expect(html).toContain('value="3"');
  });

  it('says it is not entered rather than showing a zero', () => {
    const html = renderToStaticMarkup(<FixHours mode="rules" hours={null} />);
    expect(html).toContain('placeholder="not entered"');
    expect(html).not.toContain('value="0"');
  });
});
