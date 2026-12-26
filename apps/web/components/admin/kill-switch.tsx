'use client';

import { useState } from 'react';

import { Pill, SlideToConfirm } from '@fortitude/ui';

import { engageKill, releaseKill } from '../../lib/api/actions';
import type { KillSwitch } from '../../lib/wire/admin';

/**
 * The global kill switch (S33, Z1), on the Kisa design: "Pause everyone".
 *
 * **Engaging is a slide**, with the reason optional, because it must be
 * deliberate and still fast: within 2 seconds every strategy and agent halts
 * and waiting entries are cancelled. Stops and targets stay, and the screen
 * says so, because that is the part a founder reaching for this needs to be
 * sure of. The admin screen is not one a push opens, so a slide may live here.
 *
 * **Releasing is two steps and the reason is required.** Nothing restarts by
 * itself: each owner resumes his own, one at a time.
 *
 * Both go to the api (`POST /v1/admin/kill`, `POST /v1/admin/kill/release`),
 * which writes the audit rows. The panel changes only when the server confirms,
 * and a refusal shows the server's own sentence.
 */

type Busy = { state: 'idle' } | { state: 'working' } | { state: 'failed'; message: string };

export function KillSwitchPanel({ initial }: { initial: KillSwitch }) {
  const [state, setState] = useState<KillSwitch>(initial);
  const [reason, setReason] = useState('');
  const [releasing, setReleasing] = useState<'no' | 'reason' | 'confirm'>('no');
  const [busy, setBusy] = useState<Busy>({ state: 'idle' });
  const [told, setTold] = useState<number | null>(null);

  async function engage() {
    setBusy({ state: 'working' });
    const why = reason.trim() === '' ? null : reason.trim();
    const result = await engageKill(why);
    if (!result.ok) {
      setBusy({ state: 'failed', message: result.message });
      return;
    }
    setTold(result.value.tradersAlerted);
    setState({ engaged: true, reason: why, engagedAt: null });
    setReason('');
    setBusy({ state: 'idle' });
  }

  async function release() {
    setBusy({ state: 'working' });
    const result = await releaseKill(reason.trim());
    if (!result.ok) {
      setBusy({ state: 'failed', message: result.message });
      return;
    }
    setTold(result.value.tradersAlerted);
    setState({ engaged: false, reason: null, engagedAt: null });
    setReason('');
    setReleasing('no');
    setBusy({ state: 'idle' });
  }

  const failed =
    busy.state === 'failed' ? (
      <p role="alert" className="text-down mt-2 text-[13px]">
        {busy.message}
      </p>
    ) : null;

  if (state.engaged) {
    return (
      <section
        id="kill"
        aria-label="Pause everyone"
        className="rounded-card border-risk/40 bg-risk-band shadow-card border p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xl font-bold">Trading is paused for everyone</h2>
          <Pill tone="danger">Paused</Pill>
        </div>
        <p className="text-fg-2 mt-1 text-sm">
          Every strategy and agent is halted and waiting entries are cancelled. Stops and targets
          are still in place on every open position. Logged in the audit trail.
        </p>
        {told === null ? null : (
          <p role="status" className="text-fg-2 mt-1 text-[13px]">
            <span className="num">{told}</span> trader{told === 1 ? '' : 's'} told.
          </p>
        )}
        {state.reason === null || state.reason === '' ? null : (
          <p className="text-fg-2 mt-1 text-[13px]">Reason given: {state.reason}</p>
        )}
        {state.engagedAt === null ? null : (
          <p className="text-fg-3 num mt-1 text-[13px]">Since {state.engagedAt}</p>
        )}

        {releasing === 'no' ? (
          <button
            type="button"
            onClick={() => setReleasing('reason')}
            className="border-line-faint bg-raised hover:bg-hover mt-4 inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold"
          >
            Release it
          </button>
        ) : (
          <div className="mt-4">
            <label htmlFor="release-reason" className="text-fg-2 block text-[13px]">
              Why are you releasing it? (required)
            </label>
            <input
              id="release-reason"
              name="release-reason"
              type="text"
              required
              maxLength={300}
              value={reason}
              onChange={(event) => {
                setReason(event.target.value);
                setReleasing('reason');
              }}
              className="rounded-control border-line-faint bg-raised text-fg mt-1 min-h-11 w-full border px-3 text-sm"
            />
            <div className="mt-3 flex flex-wrap gap-2">
              {releasing === 'confirm' ? (
                <button
                  type="button"
                  disabled={busy.state === 'working'}
                  onClick={() => void release()}
                  className="bg-fg inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold text-white disabled:opacity-60"
                >
                  {busy.state === 'working' ? 'Releasing…' : 'Yes, let new trades open again'}
                </button>
              ) : (
                <button
                  type="button"
                  disabled={reason.trim().length === 0}
                  onClick={() => setReleasing('confirm')}
                  className="bg-fg inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold text-white disabled:opacity-50"
                >
                  Release it
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  setReleasing('no');
                  setReason('');
                }}
                className="border-line-faint bg-raised hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-4 text-sm"
              >
                Leave it paused
              </button>
            </div>
            <p className="text-fg-3 mt-2 text-[13px]">
              Nothing restarts by itself. Each owner resumes his own, one at a time.
            </p>
            {failed}
          </div>
        )}
      </section>
    );
  }

  return (
    <section
      id="kill"
      aria-label="Pause everyone"
      className="rounded-card border-line-strong bg-raised shadow-card border p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xl font-bold">Pause everyone</h2>
        <Pill tone="neutral">Trading normally</Pill>
      </div>
      <p className="text-fg-2 mt-1 max-w-[720px] text-sm">
        Stop all trading: within 2 seconds this halts every strategy and agent for every trader and
        cancels every entry still waiting. <b className="text-fg">Stops and targets stay.</b> No one
        can open a new trade until you release it, and releasing it needs a reason.
      </p>
      {told === null ? null : (
        <p role="status" className="text-fg-2 mt-1 text-[13px]">
          Released. <span className="num">{told}</span> trader{told === 1 ? '' : 's'} told.
        </p>
      )}
      <div className="mt-3 max-w-xl">
        <label htmlFor="engage-reason" className="text-fg-2 block text-[13px]">
          Reason (optional)
        </label>
        <input
          id="engage-reason"
          name="engage-reason"
          type="text"
          maxLength={300}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          className="rounded-control border-line-faint bg-high text-fg mt-1 min-h-11 w-full border px-3 text-sm"
        />
        <div className="mt-3">
          <SlideToConfirm
            label="Slide to pause everyone"
            disabled={busy.state === 'working'}
            disabledReason={busy.state === 'working' ? 'Pausing…' : undefined}
            onConfirm={() => void engage()}
          />
        </div>
        <p className="text-fg-3 mt-1.5 text-xs">A slide, never a tap. Logged in the audit trail.</p>
        {failed}
      </div>
    </section>
  );
}
