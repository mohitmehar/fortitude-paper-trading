'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';

import { MoneyText } from '@fortitude/ui';

import {
  cancelEntry as cancelEntryAction,
  closePosition as closePositionAction,
  moveStop as moveStopAction,
  previewClose as previewCloseAction,
  previewStop as previewStopAction,
  type Outcome,
} from '../lib/api/actions';
import { usdIn, usdPrice } from '../lib/usd';
import {
  ifStopHitsPaise,
  type ClosedOne,
  type CloseOnePreview,
  type EntryCancelledView,
  type StopMovedView,
  type StopPreviewView,
} from '../lib/api/decode/exits';

/**
 * Close, Move stop and Cancel entry on S25, wired to the server (O6).
 *
 * Three rules shape this, and each is the server's to keep, not ours to fake:
 *
 * - **Nothing is shown as done that the server did not confirm.** Every line
 *   after an action is the server's own `message`; a failed call shows the
 *   server's reason, keeps the old stop, and never wears success colours.
 * - **The close is said in rupees before it happens** (rule 1). The preview is
 *   read first, and the confirm button under it carries the figure: two steps,
 *   no slide, because S25 is reachable from a push (rule 15) and closing is an
 *   exit, not an approval. The result outlives the card because the server
 *   keeps it: the receipt and the Closed list read `GET /v1/trades/closed`.
 * - **Nothing here refuses an exit for an old price** (rule 11). A stale
 *   preview says how old it is and the slide stays live.
 *
 * The stop is a rupee price a unit, the price the ticket takes. The browser
 * never converts it to dollars and never works out the loss: the server turns
 * the rupees into the api's price, and every "if it hits" figure is the api's
 * (the preview, then the move's own answer). The only thing compared here is
 * which side of the old stop the new price sits on, to warn when a move goes
 * further from the price. There is no "remove stop" control, and the field
 * cannot be sent empty: the api has no way to remove a stop either (rule 2).
 *
 * The actions are injectable so a static render can mount this without a
 * network; the defaults are the real calls.
 */

export type ExitActions = {
  previewClose: (symbol: string) => Promise<Outcome<CloseOnePreview>>;
  closePosition: (symbol: string) => Promise<Outcome<ClosedOne>>;
  moveStop: (symbol: string, stopRupees: string) => Promise<Outcome<StopMovedView>>;
  previewStop?: (symbol: string, stopRupees: string) => Promise<StopPreviewView | null>;
  cancelEntry: (orderId: string) => Promise<Outcome<EntryCancelledView>>;
};

const REAL: ExitActions = {
  previewClose: previewCloseAction,
  closePosition: closePositionAction,
  moveStop: moveStopAction,
  previewStop: previewStopAction,
  cancelEntry: cancelEntryAction,
};

/** What he types for a rupee price: digits, Indian commas, an optional paisa part. */
const RUPEE_PRICE = /^\d[\d,]*(\.\d{1,2})?$/;

/** The design's `.btn.ghost.sm`: a white pill on a hairline. */
const BUTTON =
  'border-line-faint bg-raised text-fg hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold transition-colors disabled:opacity-60';

/** The inline panel under a card: no modals (the design's `.panel`). */
const PANEL =
  'rounded-kisa border-line bg-bg animate-rise mt-3.5 scroll-mt-24 border px-4 py-4 sm:px-[18px]';

const INK =
  'bg-fg hover:bg-fg/85 inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold text-white disabled:opacity-60';

const SOFT =
  'bg-paper-2 text-fg hover:bg-line-faint inline-flex min-h-11 items-center rounded-full px-4 text-sm font-semibold disabled:opacity-60';

function Shield() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true" className="text-up">
      <path d="M12 2l8 3v6c0 5-3.4 9.4-8 11-4.6-1.6-8-6-8-11V5z" fill="currentColor" />
    </svg>
  );
}

type Panel = 'none' | 'close' | 'stop';

function useRefresh(): () => void {
  // The figures on the card come from the server's render; after a change the
  // page is read again rather than patched here.
  const router = useRouter();
  return () => router.refresh();
}

/** Under half a rupee reads as ₹0 once the paise are dropped: then it is no gain and no loss. */
const roundsToNothing = (paise: number) => Math.abs(paise) < 50;

/** Scroll a panel into view when it opens, so a tap never looks dead (the panel opens below the fold). */
function useRevealed(open: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open) ref.current?.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
  }, [open]);
  return ref;
}

/** "3,49,600" for the field: whole rupees, Indian grouping. */
function wholeRupeeText(paise: string | null): string {
  if (paise === null || !/^\d+$/.test(paise)) return '';
  const rupees = BigInt(paise) / 100n;
  return new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 }).format(rupees);
}

/** Digits and a decimal point from what he typed: "₹3,49,600" -> "349600". */
function plainRupees(text: string): string {
  return text.replace(/[₹,\s]/g, '');
}

/** True when the typed price puts the stop further from the price than the current one. */
export function furtherFromPrice(
  typed: string,
  currentPaise: string | null,
  direction: 'up' | 'down',
): boolean | null {
  if (currentPaise === null || !/^\d+$/.test(currentPaise)) return null;
  const m = /^(\d+)(?:\.(\d{1,2}))?$/.exec(plainRupees(typed));
  if (m === null) return null;
  // The field shows whole rupees, so compare in whole rupees: an unchanged field is no move.
  const paise = (BigInt(`${m[1]}${(m[2] ?? '').padEnd(2, '0')}`) + 50n) / 100n;
  const now = (BigInt(currentPaise) + 50n) / 100n;
  if (paise === now) return false;
  // A stop under an up trade (over a down trade) is further away the lower (higher) it is.
  return direction === 'up' ? paise < now : paise > now;
}

export function PositionActions({
  symbol,
  displayName,
  direction = 'up',
  stopPrice,
  stopRupeePaise = null,
  lossAtStopPaise = null,
  lossAtStop = null,
  extra,
  actions = REAL,
}: {
  symbol: string;
  displayName: string;
  /** The way the trade went in, for the closing receipt and for "further from the price". */
  direction?: 'up' | 'down';
  /** The stop in dollars, for the details line only. */
  stopPrice: string | null;
  /** The stop as rupees a unit, integer paise: what the field starts with. Null without a rate. */
  stopRupeePaise?: string | null;
  /** `loss_at_stop_paise` from the positions read: positive is a loss. */
  lossAtStopPaise?: string | null;
  /** What the stop costs now, rendered by the server card: "−₹500" or "+₹120 kept". */
  lossAtStop?: ReactNode;
  /** Another control for the row, after Close and Move stop (Ask Kisa). */
  extra?: ReactNode;
  actions?: ExitActions;
}) {
  const refresh = useRefresh();
  const stopId = useId();
  const [panel, setPanel] = useState<Panel>('none');
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<CloseOnePreview | null>(null);
  const [stop, setStop] = useState(wholeRupeeText(stopRupeePaise));
  const [stopCost, setStopCost] = useState<StopPreviewView | null>(null);
  const [said, setSaid] = useState<{ tone: 'ok' | 'error' | 'warn'; text: string } | null>(null);
  const [moved, setMoved] = useState<StopMovedView | null>(null);
  const panelRef = useRevealed(panel !== 'none');

  // The api prices the typed stop, a moment after he stops typing. Without a
  // figure (no route yet, or not readable) the panel just says nothing about it.
  const previewStop = actions.previewStop;
  useEffect(() => {
    if (panel !== 'stop' || previewStop === undefined) return;
    const typed = plainRupees(stop);
    if (!RUPEE_PRICE.test(typed)) return;
    let live = true;
    const timer = window.setTimeout(() => {
      void previewStop(symbol, typed).then((cost) => {
        if (live) setStopCost(cost);
      });
    }, 350);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [stop, panel, symbol, previewStop]);

  const openClose = async () => {
    if (panel === 'close') {
      setPanel('none');
      return;
    }
    setPanel('close');
    setPreview(null);
    setSaid(null);
    setBusy(true);
    const result = await actions.previewClose(symbol);
    setBusy(false);
    if (result.ok) setPreview(result.value);
    else setSaid({ tone: 'error', text: result.message });
  };

  const confirmClose = async () => {
    setBusy(true);
    const result = await actions.closePosition(symbol);
    setBusy(false);
    setPanel('none');
    if (result.ok) {
      // The receipt and the Closed list are the server's record of the trade
      // (`GET /v1/trades/closed`), read again by the refresh below.
      setSaid({ tone: 'ok', text: result.value.message });
      refresh();
    } else {
      setSaid({ tone: 'error', text: result.message });
    }
  };

  const typed = plainRupees(stop);
  const wider = furtherFromPrice(typed, stopRupeePaise, direction);
  const hits = stopCost === null ? null : ifStopHitsPaise(stopCost);
  const costBigger =
    hits !== null && lossAtStopPaise !== null && /^-?\d+$/.test(lossAtStopPaise)
      ? -hits > Number(lossAtStopPaise)
      : null;
  // The api's refusal, before he confirms: the same check the move runs.
  const refused = stopCost !== null && !stopCost.allowed ? stopCost.message : null;
  const movedHits = moved === null ? null : ifStopHitsPaise(moved);
  const movedBefore =
    moved === null
      ? null
      : ifStopHitsPaise({
          atRiskPaise: moved.previousAtRiskPaise,
          lossAtStopPaise: moved.previousLossAtStopPaise,
        });

  const submitStop = async () => {
    if (!RUPEE_PRICE.test(typed)) {
      setSaid({
        tone: 'error',
        text: 'Type the new stop as a rupee price. A stop cannot be removed.',
      });
      return;
    }
    setBusy(true);
    setMoved(null);
    const result = await actions.moveStop(symbol, typed);
    setBusy(false);
    if (result.ok) {
      setPanel('none');
      setMoved(result.value);
      // Whole rupees from the api's figures; its own sentence only when it sent no figure.
      const figure = result.value.lossAtStopPaise !== null;
      const widened = result.value.direction === 'widened';
      setSaid({
        tone: widened ? 'warn' : 'ok',
        text: figure
          ? `Stop moved to ₹${wholeRupeeText(String(BigInt(typed.split('.')[0]) * 100n))}.${widened ? ' It is further from the price, so the loss is bigger.' : ''}`
          : result.value.message,
      });
      refresh();
    } else {
      // The old stop is still in place, and the panel stays open with the
      // server's sentence: a refusal is never dressed as a success.
      setMoved(null);
      setSaid({ tone: 'error', text: result.message });
    }
  };

  const tone = said?.tone;
  const sayClass = tone === 'error' ? 'text-down' : tone === 'warn' ? 'text-amber' : 'text-up';

  return (
    <div className="mt-3.5">
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={openClose}
          aria-expanded={panel === 'close'}
          disabled={busy}
          className={BUTTON}
        >
          Close
        </button>
        <button
          type="button"
          onClick={() => {
            setSaid(null);
            setMoved(null);
            setPanel(panel === 'stop' ? 'none' : 'stop');
          }}
          aria-expanded={panel === 'stop'}
          disabled={busy}
          className={BUTTON}
        >
          Move stop
        </button>
        {extra}
      </div>

      {panel === 'close' ? (
        <div ref={panelRef} className={PANEL}>
          {preview === null ? (
            <p className="text-fg-2 text-[13px]">{busy ? 'Working out the result…' : ''}</p>
          ) : (
            <>
              <p className="font-display flex flex-wrap items-baseline gap-x-2.5 text-xl font-semibold">
                {preview.resultPaise === null ? (
                  <>
                    Closing {displayName} now: <span className="text-fg-3">not known</span>
                  </>
                ) : roundsToNothing(preview.resultPaise) ? (
                  <>Closing now: no gain, no loss</>
                ) : (
                  <>
                    Closing now {preview.resultPaise < 0 ? 'costs you' : 'gives you'}
                    {/* "Costs you ₹2", not "costs you -₹2": the verb carries the sign. */}
                    <MoneyText
                      paise={String(preview.resultPaise).replace(/^-/, '')}
                      whole
                      size="md"
                      tone={preview.resultPaise < 0 ? 'down' : 'up'}
                    />
                  </>
                )}
              </p>
              <p className={`mt-1 text-[13px] ${preview.stale ? 'text-amber' : 'text-fg-2'}`}>
                {preview.message}
              </p>
              <details className="mt-1 text-[13px]">
                <summary className="text-link min-h-11 cursor-pointer leading-[44px]">
                  Details: contracts, $ price
                </summary>
                {preview.details.map((d) => (
                  <div key={d.key} className="flex justify-between gap-3 py-1">
                    <span className="text-fg-3">{d.key}</span>
                    <span className="num">{usdIn(d.value)}</span>
                  </div>
                ))}
              </details>
              <div className="mt-2 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => void confirmClose()}
                  disabled={busy}
                  className={INK}
                >
                  {busy ? (
                    'Closing…'
                  ) : preview.resultPaise === null ? (
                    'Close it'
                  ) : roundsToNothing(preview.resultPaise) ? (
                    'Close it'
                  ) : (
                    <>
                      Close for&nbsp;
                      <MoneyText paise={String(preview.resultPaise)} whole signed />
                    </>
                  )}
                </button>
                <button type="button" onClick={() => setPanel('none')} className={SOFT}>
                  Keep it open
                </button>
              </div>
            </>
          )}
        </div>
      ) : null}

      {panel === 'stop' ? (
        <div ref={panelRef} className={`${PANEL} flex flex-col gap-2`}>
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <span className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
              Move your stop
            </span>
            <span className="text-fg-3 text-xs">Triggers on mark price</span>
          </div>
          {lossAtStop ? (
            <p className="text-fg-2 text-[13px]">
              Your stop now: <span className="whitespace-nowrap font-semibold">{lossAtStop}</span>{' '}
              if it hits
            </p>
          ) : null}
          <label htmlFor={stopId} className="text-fg-2 mt-1 text-[13px]">
            New stop price (₹ a unit)
          </label>
          <div className="relative">
            <span
              aria-hidden="true"
              className="text-fg-3 pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm"
            >
              ₹
            </span>
            <input
              id={stopId}
              inputMode="decimal"
              required
              value={stop}
              onChange={(e) => {
                setStop(e.target.value);
                setStopCost(null);
                setSaid(null);
              }}
              aria-describedby={`${stopId}-hint`}
              className="rounded-control border-line-faint bg-raised text-fg num min-h-11 w-full border pl-7 pr-3 text-sm"
            />
          </div>
          <p id={`${stopId}-hint`} className="text-fg-3 text-xs">
            The same rupee price a unit as on the ticket.
          </p>
          {hits !== null && refused === null ? (
            <p className="font-display text-xl font-semibold" aria-live="polite">
              If the stop hits:{' '}
              <MoneyText
                paise={String(hits)}
                whole
                signed={hits > 0}
                tone={hits < 0 ? 'down' : 'up'}
                className="whitespace-nowrap"
              />
            </p>
          ) : null}
          {refused !== null ? (
            <p role="alert" data-part="stop-refused" className="text-down text-[13px] font-medium">
              {refused}
            </p>
          ) : null}
          {refused === null && (costBigger === true || (costBigger === null && wider === true)) ? (
            <p
              role="status"
              className="rounded-section border-warn-line bg-warn-bg text-fg border px-3 py-2 text-[13px] font-medium"
            >
              This stop is further from the price, so you would lose more than you would with your
              stop now.
            </p>
          ) : null}
          <details className="text-[13px]">
            <summary className="text-link min-h-11 cursor-pointer leading-[44px]">
              Details: dollar price
            </summary>
            <div className="flex justify-between gap-3 py-1">
              <span className="text-fg-3">Your stop now</span>
              <span className="num">{stopPrice === null ? 'None' : `$${usdPrice(stopPrice)}`}</span>
            </div>
          </details>
          <p className="text-fg-2 text-[13px]">
            Your stop stays where it is until the new one is in place.
          </p>
          <p className="text-fg flex items-center gap-1.5 text-[13px] font-semibold">
            <Shield />
            You can move it. You can&apos;t remove it.
          </p>
          {said !== null && said.tone === 'error' ? (
            <p role="alert" className="text-down text-[13px] font-medium">
              {said.text} Your stop has not changed.
            </p>
          ) : null}
          <div className="mt-1 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={submitStop}
              disabled={busy || refused !== null}
              className={INK}
            >
              {busy ? 'Moving…' : 'Move the stop'}
            </button>
            <button type="button" onClick={() => setPanel('none')} className={SOFT}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {said === null || (panel === 'stop' && said.tone === 'error') ? null : (
        <div
          role={tone === 'error' ? 'alert' : 'status'}
          className={`mt-3 text-[13px] ${sayClass}`}
        >
          <p>{said.text}</p>
          {movedHits !== null ? (
            <p className="mt-0.5">
              If the stop hits:{' '}
              <MoneyText
                paise={String(movedHits)}
                whole
                signed={movedHits > 0}
                tone={movedHits < 0 ? 'down' : 'up'}
                className="whitespace-nowrap font-semibold"
              />
              {movedBefore !== null ? (
                <>
                  {' '}
                  (it was{' '}
                  <MoneyText
                    paise={String(movedBefore)}
                    whole
                    signed={movedBefore > 0}
                    className="whitespace-nowrap"
                  />
                  )
                </>
              ) : null}
            </p>
          ) : null}
        </div>
      )}
    </div>
  );
}

export function CancelEntryButton({
  orderId,
  label = 'Cancel entry',
  tone = 'ghost',
  actions = REAL,
}: {
  orderId: string;
  label?: string;
  tone?: 'ghost' | 'ink';
  actions?: ExitActions;
}) {
  const refresh = useRefresh();
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ tone: 'ok' | 'error'; text: string } | null>(null);

  const cancel = async () => {
    setBusy(true);
    const result = await actions.cancelEntry(orderId);
    setBusy(false);
    setSaid(
      result.ok
        ? { tone: 'ok', text: result.value.message }
        : { tone: 'error', text: result.message },
    );
    if (result.ok) refresh();
  };

  return (
    <span className="flex flex-col items-end gap-1">
      <button
        type="button"
        onClick={cancel}
        disabled={busy}
        className={tone === 'ink' ? INK : BUTTON}
      >
        {busy ? 'Cancelling…' : label}
      </button>
      {said === null ? null : (
        <span
          role={said.tone === 'error' ? 'alert' : 'status'}
          className={`text-[13px] ${said.tone === 'error' ? 'text-down' : 'text-up'}`}
        >
          {said.text}
        </span>
      )}
    </span>
  );
}
