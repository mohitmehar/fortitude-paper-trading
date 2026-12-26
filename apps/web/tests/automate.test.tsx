import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

import { marketOwners } from '../components/automate/owners';
import { istDay } from '../components/automate/dates';
import { RunningRow } from '../components/automate/running-row';
import { SignalReview } from '../components/automate/signal-review';
import { openSignalCard, switchRun } from '../lib/api/actions';
import { agentIsOn, decodeAgentStatus } from '../lib/api/decode/automate';
import { decodeLimits } from '../lib/api/decode/trust';
import { limitsDocument } from '../lib/server/wire/trust';
import type { RunAutonomy } from '../lib/wire/trust';

/**
 * The Automate hub reads five server answers and groups them; it computes
 * nothing a trader acts on. These pin the grouping, so "Who is trading what"
 * can only ever say what the server said.
 */

function run(partial: Partial<RunAutonomy> & Pick<RunAutonomy, 'name' | 'kind' | 'instrument'>) {
  return {
    id: partial.name,
    approval: 'confirm_each',
    confirmedTrades: 0,
    confirmedTradesNeeded: 5,
    cleanDays: 0,
    cleanDaysNeeded: 7,
    automaticAvailable: false,
    missedCards: 0,
    ...partial,
  } as RunAutonomy;
}

describe('who is trading what', () => {
  it('names each run against its market, and his own trade where no run is', () => {
    const owners = marketOwners(
      [
        run({ name: 'Gold dip buyer', kind: 'rules', instrument: 'Gold' }),
        run({ name: 'Oil thesis', kind: 'agent', instrument: 'Oil' }),
      ],
      ['Silver'],
    );
    expect(owners).toEqual([
      { market: 'Gold', who: 'Gold dip buyer', kind: 'rules', paused: false },
      { market: 'Oil', who: 'Oil thesis', kind: 'agent', paused: false },
      { market: 'Silver', who: 'You, by hand', kind: 'manual', paused: false },
    ]);
  });

  it('does not list a run’s own position a second time as his', () => {
    const owners = marketOwners(
      [run({ name: 'Gold trend', kind: 'strategy', instrument: 'Gold' })],
      ['gold', 'Gold'],
    );
    expect(owners.map((o) => o.who)).toEqual(['Gold trend']);
  });

  it('splits an agent that covers several markets into one row each', () => {
    const owners = marketOwners(
      [run({ name: 'Thesis agent', kind: 'agent', instrument: 'Gold, Silver' })],
      [],
    );
    expect(owners.map((o) => o.market)).toEqual(['Gold', 'Silver']);
    // Its generic internal name reads as the design's "Event agent".
    expect(owners.map((o) => o.who)).toEqual(['Event agent', 'Event agent']);
  });

  it('shows both when two share a market, rather than picking one', () => {
    // The server enforces one owner; if it ever answered two, hiding one
    // would hide the only thing worth seeing.
    const decoded = decodeLimits(limitsDocument());
    const gold = marketOwners(decoded.runs, []).filter((o) => o.market === 'Gold');
    expect(gold.length).toBeGreaterThan(1);
  });

  it('marks a paused run as paused', () => {
    const owners = marketOwners(
      [
        run({
          name: 'Silver breakout',
          kind: 'rules',
          instrument: 'Silver',
          paused: { reason: 'You paused it.', until: null } as RunAutonomy['paused'],
        }),
      ],
      [],
    );
    expect(owners[0]?.paused).toBe(true);
  });
});

describe('the event agent, as the hub reads it', () => {
  const body = {
    instruments: [
      { id: 'gold', name: 'Gold' },
      { id: 'oil', name: 'Oil' },
    ],
    approval_note: 'Every trade it proposes comes to you to confirm.',
    next_event_note: 'Next: US inflation, 10 Dec, 7:00 pm.',
    current: {
      status: 'signed',
      version: 2,
      signed_at: '2026-11-10T10:00:00+00:00',
      expires_at: '2026-11-26T10:00:00+00:00',
      event_types: ['us_cpi'],
      instruments: ['oil'],
      budget_paise: 1_000_000,
    },
  };

  it('reads whether it is on, for which markets, and until when', () => {
    const agent = decodeAgentStatus(body);
    expect(agent.status).toBe('signed');
    expect(agent.instruments).toEqual(['oil']);
    expect(agent.instrumentNames.oil).toBe('Oil');
    expect(istDay(agent.expiresAt!)).toBe('26 Nov');
    expect(agentIsOn(agent, new Date('2026-11-17T00:00:00Z'))).toBe(true);
    expect(agentIsOn(agent, new Date('2026-11-27T00:00:00Z'))).toBe(false);
  });

  it('reads a trader who never signed one as off', () => {
    const agent = decodeAgentStatus({ ...body, current: null });
    expect(agent.status).toBeNull();
    expect(agentIsOn(agent, new Date())).toBe(false);
  });
});

describe('dates on the hub', () => {
  it('shows the Asia/Kolkata day, and an unreadable value as it came', () => {
    // 20:00 UTC on the 11th is already the 12th in India.
    expect(istDay('2026-11-11T20:00:00+00:00')).toBe('12 Nov');
    expect(istDay('6 Nov 2026, 19:42')).toBe('6 Nov 2026, 19:42');
  });
});

describe('one run under "Running now"', () => {
  const asks = run({
    id: 'r1',
    name: 'Gold trend',
    kind: 'strategy',
    instrument: 'Gold',
    modeLabel: 'Asks you each time',
    checkLine: 'Last checked 25 Dec, 05:31 IST.',
    lastSignal: { at: '2026-12-25T00:00:00+00:00', line: 'Buy signal. Waiting for you.' },
    waiting: { signalId: 'sig-1', until: '2026-12-25T03:30:00+00:00' },
  });

  it('shows its mode, its last look, its last signal and the trade that waits', () => {
    const html = renderToStaticMarkup(<RunningRow run={asks} />);
    expect(html).toContain('Asks you each time');
    expect(html).toContain('Last checked 25 Dec, 05:31 IST.');
    expect(html).toContain('Buy signal. Waiting for you.');
    expect(html).toContain('href="/automate/review/sig-1"');
    expect(html).toContain('aria-label="Pause Gold trend"');
    expect(html).toContain('aria-label="Switch off Gold trend"');
  });

  it('offers Resume when paused, and no review when nothing waits', () => {
    const html = renderToStaticMarkup(
      <RunningRow
        run={{ ...asks, waiting: undefined, paused: { reason: 'You paused it.', until: null } }}
      />,
    );
    expect(html).toContain('aria-label="Resume Gold trend"');
    expect(html).toContain('You paused it.');
    expect(html).not.toContain('Review trade');
  });

  it('lists an ended run with its open trade, as Ended and with no controls', () => {
    const doc = limitsDocument() as { runs: Record<string, unknown>[] };
    const line = 'Switched off. Its trade is still open and keeps its stop.';
    const [, dip] = decodeLimits({
      ...doc,
      runs: doc.runs.map((r) => (r.kind === 'rules' ? { ...r, ended: true, check_line: line } : r)),
    }).runs;
    const waiting = { signalId: 'sig-1', until: '2026-12-25T03:30:00+00:00' };
    const html = renderToStaticMarkup(<RunningRow run={{ ...dip!, waiting }} />);
    expect(html).toContain('>Ended<');
    expect(html).toContain(line);
    expect(html).not.toContain('>Running<');
    expect(html).not.toContain('<button');
    expect(html).not.toContain('Review trade');
    expect(decodeLimits(doc).runs[0]?.ended).toBe(false);
  });

  it('gives the agent no controls here', () => {
    const html = renderToStaticMarkup(
      <RunningRow run={run({ name: 'Oil thesis', kind: 'agent', instrument: 'Oil' })} />,
    );
    expect(html).not.toContain('<button');
  });
});

describe('the calls behind it', () => {
  afterEach(() => vi.unstubAllGlobals());

  function answer(status: number, body: unknown) {
    const fetcher = vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status })));
    vi.stubGlobal('fetch', fetcher);
    return fetcher;
  }

  it('switches a run off and returns the server’s sentence', async () => {
    const fetcher = answer(200, { run_id: 'r1', status: 'stopped', message: 'Switched off.' });
    const result = await switchRun('r1', 'switch-off');
    expect(fetcher).toHaveBeenCalledWith(
      '/api/v1/runs/r1/switch-off',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(result.ok && result.value.status).toBe('stopped');
  });

  it('shows a trade that is gone in the server’s words', async () => {
    answer(409, { detail: 'That trade is no longer waiting.' });
    expect(await openSignalCard('sig-1')).toEqual({
      ok: false,
      message: 'That trade is no longer waiting.',
    });
  });

  it('asks for no card while the server renders the page', () => {
    const fetcher = answer(200, {});
    expect(renderToStaticMarkup(<SignalReview signalId="sig-1" />)).toContain('Building the card');
    expect(fetcher).not.toHaveBeenCalled();
  });
});
