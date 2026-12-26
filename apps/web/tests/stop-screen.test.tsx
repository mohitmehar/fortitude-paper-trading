import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

// The screen refreshes the page behind it after a close-all; a static render has no router.
vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: () => undefined }) }));

import { StopScreen, StoppedPanel } from '../components/stop-screen';
import { decodeStopReceipt } from '../lib/api/decode/stop';

/**
 * S26, rendered. The repo has no DOM harness, so these are static renders:
 * enough to prove the screen mounts without throwing and that a halted trader
 * is shown the server's own sentences and a way back on - which is what the
 * type checker cannot tell us.
 *
 * Every receipt here goes through the decoder from the api's own shape, so a
 * renamed wire field fails here instead of rendering `undefined` at someone.
 */

const RECEIPT = {
  engaged_at: '2026-11-24T09:30:00Z',
  halted: [
    { kind: 'strategy_run', owner_id: 'run-1', was: 'running' },
    { kind: 'agent', owner_id: 'agent-1', was: 'live_auto' },
  ],
  cancelled_entries: ['FT-1124-0001-E'],
  cancelled_cards: ['card-1'],
  kept_stops: ['FT-1124-0002-S'],
  positions_kept: 2,
  elapsed_ms: 180,
  repeat: false,
  message: 'Everything is paused. Your stops are still in place.',
  kept_message: '2 open trades keep their stops. STOP does not sell anything.',
};

const noop = async () => undefined;

describe('the STOP screen renders', () => {
  it('mounts live and says it is checking before it knows', () => {
    const html = renderToStaticMarkup(<StopScreen />);
    expect(html).toContain('Stop everything');
    expect(html).toContain('Checking');
    // The old screen told the trader STOP was not connected. It must never
    // say that again now that it is.
    expect(html).not.toContain('not connected');
  });

  it('mounts the demo variant and marks itself as one', () => {
    const html = renderToStaticMarkup(<StopScreen demo />);
    expect(html).toContain('Demo screen');
    expect(html).toContain('STOP');
  });

  it('shows a halted trader the sentences the server sent', () => {
    const receipt = decodeStopReceipt(RECEIPT);
    expect(receipt).not.toBeNull();
    const html = renderToStaticMarkup(
      <StoppedPanel
        receipt={receipt}
        message={RECEIPT.message}
        byPlatform={false}
        busy={false}
        onResume={noop}
      />,
    );
    expect(html).toContain('Everything is paused');
    expect(html).toContain('2 open trades keep their stops');
    expect(html).toContain('1 order that was waiting to open a trade was cancelled');
    // One button per halted owner, plus the one that lets him trade again.
    expect(html).toContain('Turn this strategy back on');
    expect(html).toContain('Turn this agent back on');
    expect(html).toContain('Let me place trades again');
  });

  it('offers no way back on when Fortitude paused it', () => {
    const html = renderToStaticMarkup(
      <StoppedPanel
        receipt={null}
        message="Trading is paused by Fortitude."
        byPlatform
        busy={false}
        onResume={noop}
      />,
    );
    expect(html).toContain('Trading is paused by Fortitude');
    expect(html).not.toContain('Let me place trades again');
  });

  it('says nothing about cancelled orders when there were none', () => {
    const receipt = decodeStopReceipt({
      ...RECEIPT,
      cancelled_entries: [],
      positions_kept: 0,
      kept_stops: [],
      kept_message: null,
    });
    const html = renderToStaticMarkup(
      <StoppedPanel
        receipt={receipt}
        message="Nothing was running."
        byPlatform={false}
        busy={false}
        onResume={noop}
      />,
    );
    expect(html).toContain('Nothing was running');
    expect(html).not.toContain('waiting to open a trade');
  });
});
