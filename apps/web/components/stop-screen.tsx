'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';

import { Callout, MoneyText, StopButton } from '@fortitude/ui';

import {
  closeAll,
  previewCloseAll,
  readStopState,
  resumeStop,
  stopEverything,
} from '../lib/api/actions';
import type { ClosePreview, HaltedOwner, StopReceipt, StopState } from '../lib/api/decode/stop';
// Relative, not the `@/` alias: vitest resolves no alias here, and this
// screen is rendered in a test (tests/stop-screen.test.tsx).
import { stopScreen } from '../lib/fixtures';
import { plainPaused } from '../lib/paused-copy';
import { formatIstTime } from '../lib/time';
import { wholeRupeesIn } from '../lib/why-words';

/**
 * S26, drawn as the design's brake (docs/design/kisa/positions.html, "STOP").
 * One tap, no confirmation dialog: it halts every strategy and agent and
 * cancels anything waiting to open a position. Stops and targets are left
 * exactly where they are, which is why it is safe to press without being asked
 * "are you sure".
 *
 * Three rules this screen keeps, because it is the screen a frightened person
 * is looking at:
 *
 * 1. **It never says "paused" on its own authority.** Every state shown comes
 *    from a receipt the server sent. A failed call says what failed and leaves
 *    the button unpressed; it never shows a halt that did not happen.
 * 2. **Every sentence is the server's.** The reassurance about stops, the
 *    rupee result, the refusals - all of it arrives worded, so there is no
 *    second copy of those words in this bundle to drift out of step. The
 *    receipt's other lines are counts of the ids the server returned.
 * 3. **Closing is a separate, two-step choice.** The figure is shown first and
 *    confirmed against a token the server will not take twice or late.
 *
 * `compact` is the same card in the side column of S25. Positions is reachable
 * from a push, and turning things back on widens what can trade, so the compact
 * card offers no resume: it links here for that (rule 15).
 */
/** What STOP would act on, counted by the server page from its own reads. */
export interface StopRunning {
  /** Entries still waiting to fill: STOP cancels these. */
  waiting: number;
  /** Open trades with a stop on: STOP leaves these. */
  stopsOn: number;
}

export function StopScreen({
  demo = false,
  compact = false,
  running,
}: {
  demo?: boolean;
  compact?: boolean;
  running?: StopRunning;
}) {
  if (demo) return <DemoStopScreen />;
  return <LiveStopScreen compact={compact} running={running} />;
}

/**
 * The design's "Right now" chips under the button. Only counts the page read
 * from the server are shown; the design's per-rule, per-strategy chips are left
 * out, as no read says which are running rather than paused.
 */
function RunningChips({ running }: { running: StopRunning }) {
  const chips: { key: string; text: string; kisa?: boolean }[] = [];
  if (running.waiting > 0) {
    chips.push({
      key: 'waiting',
      text:
        running.waiting === 1
          ? '1 order waiting to fill'
          : `${running.waiting} orders waiting to fill`,
    });
  }
  if (running.stopsOn > 0) {
    chips.push({
      key: 'stops',
      text:
        running.stopsOn === 1
          ? 'Stop in place on 1 open trade'
          : `Stops in place on ${running.stopsOn} open trades`,
      kisa: true,
    });
  }
  if (chips.length === 0) return null;
  return (
    <div aria-label="Right now" className="mt-3.5 flex flex-wrap justify-center gap-1.5">
      <span className="text-fg-3 w-full text-xs">Right now</span>
      {chips.map((c) => (
        <span
          key={c.key}
          className={`rounded-full px-3 py-1 text-xs font-semibold ${
            c.kisa ? 'bg-kisa-soft text-kisa-deep' : 'border-line-faint bg-raised text-fg-2 border'
          }`}
        >
          {c.text}
        </span>
      ))}
    </div>
  );
}

const CARD = 'rounded-card border-line-strong bg-raised shadow-card scroll-mt-24 border p-5 sm:p-7';

const LABEL = 'text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]';

/** The design's `.stop-big`: the calm black pill, larger, on its own screen. */
const BIG_STOP =
  'my-4 gap-3.5 px-10 py-6 font-display text-[26px] font-bold tracking-[0.08em] shadow-[0_12px_30px_rgba(21,22,26,0.22)] before:size-4 before:shadow-[0_0_0_6px_rgba(229,83,61,0.25)] hover:brightness-125 active:scale-[0.98] sm:px-12';

const SOFT_BUTTON =
  'bg-paper-2 text-fg hover:bg-line-faint inline-flex min-h-11 items-center justify-center rounded-full px-4 text-sm font-semibold disabled:opacity-60';

/** The design's outline button (btn ghost): Close everything, calmer than STOP. */
const OUTLINE_BUTTON =
  'border-line-strong bg-raised text-fg hover:bg-hover inline-flex min-h-11 items-center justify-center rounded-full border px-4 text-sm font-semibold disabled:opacity-60';

const INK_BUTTON =
  'bg-fg hover:bg-fg/85 inline-flex min-h-11 items-center justify-center rounded-full px-5 text-sm font-semibold text-white disabled:opacity-60';

function LiveStopScreen({ compact, running }: { compact: boolean; running?: StopRunning }) {
  const [state, setState] = useState<StopState | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<'stop' | 'resume' | 'preview' | 'close' | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [preview, setPreview] = useState<ClosePreview | null>(null);
  const [closed, setClosed] = useState<string | null>(null);
  const router = useRouter();
  const [expiredNote, setExpiredNote] = useState(false);
  // Close everything was refused or could not be priced: offer them one by one.
  const [closeRefused, setCloseRefused] = useState(false);

  /** Re-read the halt after an action. Handlers call this, never the effect. */
  const refresh = useCallback(async () => {
    const next = await readStopState();
    setState(next);
    setLoading(false);
  }, []);

  // The first read, with its own cancel flag: a screen that unmounts mid-fetch
  // must not come back to set state, and the effect must not set any
  // synchronously.
  useEffect(() => {
    let live = true;
    void (async () => {
      const first = await readStopState();
      if (!live) return;
      setState(first);
      setLoading(false);
    })();
    return () => {
      live = false;
    };
  }, []);

  const onStop = async () => {
    setBusy('stop');
    setFailure(null);
    const result = await stopEverything();
    setBusy(null);
    if (!result.ok) {
      // The button stays unpressed. Claiming a halt we cannot confirm is the
      // one thing this screen must never do.
      setFailure(result.message);
      await refresh();
      return;
    }
    setState({
      stopped: true,
      byPlatform: false,
      message: result.value.message,
      receipt: result.value,
    });
  };

  const onResume = async (ownerId?: string) => {
    setBusy('resume');
    setFailure(null);
    const result = await resumeStop(ownerId);
    setBusy(null);
    if (!result.ok) {
      setFailure(result.message);
      return;
    }
    await refresh();
  };

  const onPreview = async () => {
    setBusy('preview');
    setFailure(null);
    setClosed(null);
    setExpiredNote(false);
    setCloseRefused(false);
    const result = await previewCloseAll();
    setBusy(null);
    if (!result.ok) {
      setFailure(result.message);
      setCloseRefused(true);
      return;
    }
    if (result.value.token === null) setCloseRefused(true);
    setPreview(result.value);
  };

  const onCloseAll = async () => {
    if (preview?.token == null) return;
    setBusy('close');
    setFailure(null);
    const result = await closeAll(preview.token);
    setBusy(null);
    // The token is spent either way, so the priced figure goes either way.
    setPreview(null);
    if (!result.ok) {
      setFailure(result.message);
      setCloseRefused(true);
      return;
    }
    setCloseRefused(false);
    setClosed(result.value.message);
    // The positions and closed lists behind this screen are server-rendered:
    // read them again, as a single close does, so nothing stale is left.
    router.refresh();
    await refresh();
  };

  // Stable, so the countdown's interval is not torn down on every render.
  const onExpire = useCallback(() => {
    setPreview(null);
    setExpiredNote(true);
  }, []);

  const receipt = state?.receipt ?? null;

  return (
    <div className={`flex flex-col gap-5 ${compact ? '' : 'mx-auto max-w-xl'}`}>
      {failure ? (
        <Callout tone="warning">
          <span role="alert">{plainPaused(failure)}</span>
        </Callout>
      ) : null}

      {state?.byPlatform && state.message ? (
        <Callout tone="warning">{plainPaused(state.message)}</Callout>
      ) : null}

      <section id="stop-everything-card" aria-labelledby="stop-everything" className={CARD}>
        <div className="text-center">
          <span className={LABEL}>The brake</span>
          <h2 id="stop-everything" className="sr-only">
            Stop everything
          </h2>

          {loading ? (
            <p className="text-fg-2 mt-4 text-sm">Checking…</p>
          ) : state === null ? (
            <p role="status" className="text-amber mt-4 text-sm">
              This app could not read whether trading is paused. Reload before you rely on it.
            </p>
          ) : state.stopped ? null : (
            <div>
              <StopButton
                onClick={() => void onStop()}
                disabled={busy === 'stop'}
                aria-describedby="stop-what"
                className={BIG_STOP}
              >
                {busy === 'stop' ? 'Stopping…' : 'STOP'}
              </StopButton>
            </div>
          )}

          {state?.stopped ? null : (
            <p id="stop-what" className="text-fg-2 mx-auto mt-1 max-w-[34ch] text-[15px]">
              Pauses every rule, strategy and agent and cancels orders that haven&apos;t filled.{' '}
              <b className="text-fg">Your stops stay.</b>
            </p>
          )}
          {running && state !== null && !state.stopped ? <RunningChips running={running} /> : null}
        </div>

        {state?.stopped ? (
          <StoppedPanel
            receipt={receipt}
            message={state.message}
            byPlatform={state.byPlatform}
            busy={busy === 'resume'}
            onResume={onResume}
            compact={compact}
          />
        ) : null}

        <div id="close-all" className="border-line mt-6 border-t pt-5">
          <h2 className={LABEL}>Close everything</h2>

          {closed ? (
            <p role="status" className="rounded-section bg-bg text-fg-2 mt-3 px-3.5 py-2.5 text-sm">
              {wholeRupeesIn(closed)}
            </p>
          ) : null}

          {preview === null ? (
            <>
              {expiredNote ? (
                <p className="rounded-section bg-bg text-fg-2 mt-3 px-3.5 py-2.5 text-sm">
                  That price is no longer good. Prices may have moved: check again.
                </p>
              ) : null}
              <p className="text-fg-2 mt-2 text-sm">
                This closes your open trades. It is separate from STOP, and it shows you the rupee
                result before anything is closed.
              </p>
              <button
                type="button"
                onClick={() => void onPreview()}
                disabled={busy === 'preview'}
                className={`${OUTLINE_BUTTON} mt-3 w-full`}
              >
                {busy === 'preview' ? 'Checking prices…' : 'Close everything'}
              </button>
              {closeRefused ? <OneByOne /> : null}
            </>
          ) : (
            <CloseAllConfirm
              refused={closeRefused}
              preview={preview}
              busy={busy === 'close'}
              onConfirm={() => void onCloseAll()}
              onCancel={() => setPreview(null)}
              onRecheck={() => void onPreview()}
              onExpire={onExpire}
            />
          )}
        </div>
      </section>
    </div>
  );
}

/** Seconds until the server's token runs out, never below zero. */
function secondsLeft(expiresAt: string): number | null {
  const at = Date.parse(expiresAt);
  if (!Number.isFinite(at)) return null;
  return Math.max(0, Math.ceil((at - Date.now()) / 1000));
}

const RING = 2 * Math.PI * 27;

/** When closing everything at once is refused, each trade can still be closed on its own. */
function OneByOne() {
  return (
    <p data-part="one-by-one" className="text-fg-2 mt-2.5 text-sm">
      You can still close your trades one at a time, each with its rupee result first.{' '}
      <Link href="/positions" className="text-link hover:text-link-hover font-semibold">
        Close them one by one →
      </Link>
    </p>
  );
}

function CloseAllConfirm({
  refused,
  preview,
  busy,
  onConfirm,
  onCancel,
  onRecheck,
  onExpire,
}: {
  refused: boolean;
  preview: ClosePreview;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
  onRecheck: () => void;
  onExpire: () => void;
}) {
  const [left, setLeft] = useState<number | null>(() => secondsLeft(preview.expiresAt));
  const [total] = useState<number | null>(() => secondsLeft(preview.expiresAt));

  // The ring counts down to the server's own expiry. When it runs out the
  // figure goes: the server would refuse the token anyway, and a stale rupee
  // figure is worse than none.
  useEffect(() => {
    if (preview.token === null) return;
    const id = window.setInterval(() => {
      const next = secondsLeft(preview.expiresAt);
      setLeft(next);
      if (next === 0) onExpire();
    }, 1000);
    return () => window.clearInterval(id);
  }, [preview.expiresAt, preview.token, onExpire]);

  const share = left !== null && total !== null && total > 0 ? left / total : 1;

  return (
    <div className="animate-rise mt-3">
      <div className="flex items-center gap-4">
        {preview.token !== null && left !== null ? (
          <div className="relative size-16 shrink-0" aria-hidden="true">
            <svg viewBox="0 0 64 64" className="size-16 -rotate-90">
              <circle
                cx="32"
                cy="32"
                r="27"
                fill="none"
                strokeWidth="5"
                className="stroke-paper-2"
              />
              <circle
                cx="32"
                cy="32"
                r="27"
                fill="none"
                strokeWidth="5"
                strokeLinecap="round"
                className="stroke-fg transition-[stroke-dashoffset] duration-1000 ease-linear"
                strokeDasharray={RING}
                strokeDashoffset={RING * (1 - share)}
              />
            </svg>
            <span className="num absolute inset-0 grid place-items-center text-sm font-semibold">
              {left}
            </span>
          </div>
        ) : null}
        <div className="min-w-0">
          {preview.perPosition.length > 0 ? (
            <p className="font-display text-[26px] font-bold leading-tight">
              <MoneyText
                paise={preview.resultPaise}
                whole
                signed
                tone={preview.resultPaise < 0 ? 'down' : 'up'}
              />
            </p>
          ) : null}
          <p className="text-fg-2 text-sm">{wholeRupeesIn(preview.message)}</p>
          {preview.token !== null && left !== null ? (
            <p className="text-fg-3 mt-0.5 text-xs">
              Good for <span className="num">{left}</span> more seconds.
            </p>
          ) : null}
        </div>
      </div>
      {preview.perPosition.length > 0 ? (
        <ul className="divide-line text-fg-2 mt-3 divide-y text-sm">
          {preview.perPosition.map((row) => (
            <li key={row.name} className="flex justify-between py-1.5">
              <span>{row.name}</span>
              <MoneyText paise={row.paise} whole signed tone={row.paise < 0 ? 'down' : 'up'} />
            </li>
          ))}
        </ul>
      ) : null}
      {preview.token === null ? (
        <>
          <button type="button" onClick={onRecheck} className={`${OUTLINE_BUTTON} mt-3 w-full`}>
            Check again
          </button>
          {refused ? <OneByOne /> : null}
        </>
      ) : (
        <div className="mt-3.5 flex flex-wrap gap-2">
          <button type="button" onClick={onConfirm} disabled={busy} className={INK_BUTTON}>
            {busy ? 'Closing…' : 'Yes, close all'}
          </button>
          <button type="button" onClick={onCancel} className={SOFT_BUTTON}>
            Not now
          </button>
        </div>
      )}
    </div>
  );
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

function haltedLine(halted: HaltedOwner[]): string | null {
  const strategies = halted.filter((h) => h.kind === 'strategy_run').length;
  const agents = halted.filter((h) => h.kind === 'agent').length;
  const parts = [
    strategies > 0 ? plural(strategies, 'strategy', 'strategies') : null,
    agents > 0 ? plural(agents, 'agent', 'agents') : null,
  ].filter((p): p is string => p !== null);
  return parts.length === 0 ? null : `${parts.join(', ')}.`;
}

function stoppedAt(iso: string | undefined): string | null {
  if (iso === undefined) return null;
  const at = new Date(iso);
  return Number.isFinite(at.getTime()) ? `${formatIstTime(at)} IST` : null;
}

/**
 * The receipt, as the design draws it: what was halted, what was cancelled,
 * what was kept, then one resume button per owner.
 *
 * Exported for its test: this is the panel a halted trader actually reads, and
 * the repo has no DOM harness, so the only way to render it in a test is to
 * hand it a receipt directly.
 */
export function StoppedPanel({
  receipt,
  message,
  byPlatform,
  busy,
  onResume,
  compact = false,
}: {
  receipt: StopReceipt | null;
  message: string | null;
  byPlatform: boolean;
  busy: boolean;
  onResume: (ownerId?: string) => Promise<void>;
  compact?: boolean;
}) {
  const waiting = receipt?.cancelledEntries.length ?? 0;
  const cards = receipt?.cancelledCards.length ?? 0;
  const halted = receipt ? haltedLine(receipt.halted) : null;
  const at = stoppedAt(receipt?.engagedAt);
  return (
    <div>
      <div className="rounded-kisa border-line-faint bg-bg animate-rise mt-4 border border-dashed px-4 py-3.5 text-left sm:px-[18px]">
        <div className="flex items-center justify-between gap-2">
          <span className={LABEL}>{at ? `Stopped at ${at}` : 'Stopped'}</span>
          {byPlatform ? null : (
            <span className="bg-protected-bg text-up rounded-full px-2.5 py-0.5 text-xs font-semibold">
              Done
            </span>
          )}
        </div>
        <p role="status" className="text-fg mt-1.5 text-[15px] font-semibold">
          {plainPaused(message ?? 'Everything is paused.')}
        </p>
        <div className="divide-line mt-1 divide-y text-[15px]">
          {halted ? (
            <p className="py-1.5">
              <b>Halted:</b> {halted}
            </p>
          ) : null}
          {waiting > 0 ? (
            <p className="py-1.5">
              <b>Cancelled:</b>{' '}
              {waiting === 1
                ? '1 order that was waiting to open a trade was cancelled.'
                : `${waiting} orders that were waiting to open a trade were cancelled.`}
            </p>
          ) : null}
          {cards > 0 ? (
            <p className="py-1.5">
              <b>Cleared:</b>{' '}
              {cards === 1
                ? '1 trade a rule, strategy or agent had suggested, waiting for your yes.'
                : `${cards} trades a rule, strategy or agent had suggested, waiting for your yes.`}
            </p>
          ) : null}
          {receipt?.keptMessage ? (
            <p className="py-1.5">
              <b>Kept:</b> {receipt.keptMessage}
            </p>
          ) : null}
        </div>
      </div>

      {/* Z1: when Fortitude paused it there is nothing for him to turn back
          on, so no resume is offered. */}
      {byPlatform ? null : compact ? (
        <p className="mt-4 text-left text-sm">
          <Link href="/stop" className="text-link hover:text-link-hover font-semibold">
            Trading is paused. Resume on the STOP page →
          </Link>
        </p>
      ) : (
        <div className="mt-4 text-left">
          {receipt && receipt.halted.length > 0 ? (
            <>
              <span className={LABEL}>Resume one at a time</span>
              <ul className="mt-1">
                {receipt.halted.map((owner) => (
                  <li
                    key={owner.ownerId}
                    className="border-line flex flex-wrap items-center justify-between gap-2.5 border-t py-2.5 text-sm"
                  >
                    <span>
                      <b>{owner.kind === 'agent' ? 'Agent' : 'Strategy'}</b>{' '}
                      <span className="text-fg-3">· was {owner.was.replace(/_/g, ' ')}</span>
                    </span>
                    <button
                      type="button"
                      onClick={() => void onResume(owner.ownerId)}
                      disabled={busy}
                      className={SOFT_BUTTON}
                    >
                      Turn {owner.kind === 'agent' ? 'this agent' : 'this strategy'} back on
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
          <button
            type="button"
            onClick={() => void onResume()}
            disabled={busy}
            className={`${INK_BUTTON} mt-3 w-full`}
          >
            {busy ? 'Turning back on…' : 'Let me place trades again'}
          </button>
        </div>
      )}
    </div>
  );
}

/** The fixture screen, for the demo build. Nothing is sent. */
function DemoStopScreen() {
  const [stopped, setStopped] = useState(false);

  return (
    <div className="mx-auto flex max-w-xl flex-col gap-5">
      <Callout tone="info">
        Demo screen: nothing is connected here, so nothing is sent when you tap.
      </Callout>

      <section aria-labelledby="stop-everything-demo" className={`${CARD} text-center`}>
        <span className={LABEL}>The brake</span>
        <h2 id="stop-everything-demo" className="sr-only">
          Stop everything
        </h2>
        {stopped ? (
          <p role="status" className="text-up mt-4 text-sm">
            Everything is paused. Your {stopScreen.openPositions} open trades keep their stops.
          </p>
        ) : (
          <div>
            <StopButton onClick={() => setStopped(true)} className={BIG_STOP}>
              STOP
            </StopButton>
          </div>
        )}
        <p className="text-fg-2 mx-auto mt-1 max-w-[34ch] text-[15px]">
          Pauses every rule, strategy and agent and cancels orders that haven&apos;t filled.{' '}
          <b className="text-fg">Your stops stay.</b>
        </p>

        <div className="border-line mt-6 border-t pt-5 text-left">
          <h2 className={LABEL}>Close everything</h2>
          <p className="text-fg-2 mt-2 text-sm">
            Closing {stopScreen.openPositions} trades at today&apos;s prices would give
          </p>
          <p className="font-display my-1 text-[26px] font-bold">
            <MoneyText paise={stopScreen.closeAllResultPaise} whole signed />
          </p>
        </div>
      </section>
    </div>
  );
}
