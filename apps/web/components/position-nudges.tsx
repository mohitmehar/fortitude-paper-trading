'use client';

import { useState, type ReactNode } from 'react';

import { KisaFace } from '@fortitude/ui';

import { askKisa } from '../lib/api/browser';
import { useNow } from '../lib/use-now';
import { useKisa } from './kisa';
import { CancelEntryButton } from './position-actions';

/**
 * Kisa's notes on S25's cards (docs/design/kisa/positions.html): the trade
 * close to its stop, the order still half waiting, and "Ask Kisa".
 *
 * Every figure inside arrives from the server as a rendered `<MoneyText/>`
 * (the `children`/`figure` nodes); nothing here works a number out. Kisa
 * points and explains; the only action is Cancel the rest, which is the same
 * server call as "Cancel entry" and says only what the server answered.
 */

const NUDGE =
  'rounded-kisa border-nudge-line bg-raised animate-rise mt-4 flex items-start gap-3 border px-3.5 py-3 text-sm shadow-[0_6px_20px_rgba(31,191,106,0.08)]';
const WARN =
  'rounded-kisa border-warn-line animate-rise mt-4 flex items-start gap-3 border bg-[linear-gradient(180deg,#fff,#fffaf0)] px-3.5 py-3 text-sm shadow-[0_6px_20px_rgba(201,138,18,0.1)]';
const YES =
  'bg-fg hover:bg-fg/85 inline-flex min-h-11 items-center rounded-full px-4 text-[13px] font-semibold text-white';
const NO =
  'bg-paper-2 text-fg hover:bg-line-faint inline-flex min-h-11 items-center rounded-full px-4 text-[13px] font-semibold';
const NOTE = 'rounded-kisa-sm bg-bg text-fg-2 animate-rise mt-4 px-3.5 py-2.5 text-[13.5px]';

/** "Oil: ₹40 more against you and your stop closes it." (position rupees, not a price gap). Leave it, or have Kisa explain stops on this card. */
export function NearStopNudge({
  cardId,
  name,
  distance,
  loss,
}: {
  /** The card's element id, for the tour's spotlights. */
  cardId: string;
  name: string;
  /** `distance_to_stop_paise`, rendered. Null when the server had no figure. */
  distance: ReactNode | null;
  /** `loss_at_stop_paise` as a loss, rendered. Null when it is not a loss. */
  loss: ReactNode | null;
}) {
  const kisa = useKisa();
  const [left, setLeft] = useState(false);
  if (left) {
    return (
      <p role="status" className={NOTE}>
        Left as it is. Your stop is on and watching mark price.
      </p>
    );
  }
  const explain = () =>
    kisa.tour([
      {
        el: `#${cardId} [data-part="stop-end"]`,
        text: 'Your stop sits here. If the mark price reaches it, the trade closes by itself. You don’t have to be watching.',
      },
      {
        el: `#${cardId} [data-part="now"]`,
        text: 'Mark price is a fair price built from the whole market, not the last single trade. One odd trade can’t set your stop off.',
      },
      {
        el: `#${cardId} [data-part="risk"]`,
        text: 'So this is the most this trade costs. You set it when you were calm, before any of this happened.',
      },
    ]);
  return (
    <section aria-label={`${name} is close to its stop`} data-part="near-nudge" className={NUDGE}>
      <KisaFace size={28} className="mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold">
          {distance === null ? (
            <>{name} is close to your stop.</>
          ) : (
            <>
              {name}: {distance} more against you and your stop closes it.
            </>
          )}
        </p>
        <ul className="text-fg-2 mt-1.5 flex flex-col gap-1 text-[13px]">
          <li className="flex gap-2">
            <span aria-hidden="true" className="bg-fg-3 mt-[7px] size-1.5 shrink-0 rounded-full" />
            Your stop is mark price, not last trade, so one odd trade won&apos;t set it off.
          </li>
          {loss === null ? null : (
            <li className="flex gap-2">
              <span
                aria-hidden="true"
                className="bg-fg-3 mt-[7px] size-1.5 shrink-0 rounded-full"
              />
              <span>
                If it gets there, you lose {loss} in all. That&apos;s the most, and you chose it.
              </span>
            </li>
          )}
        </ul>
        <p className="text-fg-3 mt-2 text-[13px]">
          Nothing needs doing unless your reason for the trade has changed.
        </p>
        <div className="mt-2.5 flex flex-wrap gap-2">
          <button
            type="button"
            className={YES}
            onClick={() => {
              kisa.dock();
              setLeft(true);
            }}
          >
            Leave it
          </button>
          <button type="button" className={NO} onClick={explain}>
            Explain stops
          </button>
        </div>
      </div>
    </section>
  );
}

/** "Half your order is still waiting." Cancel the rest (the server's cancel), or keep waiting. */
export function PartlyFilledNudge({
  orderId,
  filled,
  ordered,
}: {
  orderId: string;
  filled: number;
  ordered: number;
}) {
  const [kept, setKept] = useState(false);
  const waiting = ordered - filled;
  if (kept) {
    return (
      <p role="status" className={NOTE}>
        Still waiting for {waiting} at your price. If they fill, the stop covers them too.
      </p>
    );
  }
  return (
    <section
      aria-label="Part of this order is still waiting"
      data-part="partly-nudge"
      className={WARN}
    >
      <KisaFace size={28} mood="oh" className="mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">
        <p>
          <b className="font-semibold">Part of your order is still waiting.</b> The stop covers the{' '}
          <span className="num">{filled}</span> that filled.
        </p>
        <p className="text-fg-2 mt-1 text-[13px]">
          The other <span className="num">{waiting}</span> are waiting at your price.
        </p>
        <div className="mt-2.5 flex flex-wrap items-start gap-2">
          <CancelEntryButton orderId={orderId} label="Cancel the rest" tone="ink" />
          <button type="button" className={NO} onClick={() => setKept(true)}>
            Keep waiting
          </button>
        </div>
      </div>
    </section>
  );
}

/**
 * "Ask Kisa" on one card: asks the server's Kisa about this trade and shows
 * her answer pointing at the card. Her sentences are code-written from his
 * records (`POST /v1/kisa/ask`); a failure says so and nothing else.
 */
export function AskKisaButton({ cardId, name }: { cardId: string; name: string }) {
  const kisa = useKisa();
  const [busy, setBusy] = useState(false);
  const ask = async () => {
    setBusy(true);
    try {
      const answer = await askKisa(`What is my stop on ${name.toLowerCase()}?`);
      const text = answer.sentences.map((s) => s.text).join(' ');
      kisa.point(
        `#${cardId} [data-part="journey"]`,
        text === '' ? 'I could not find that in your records just now.' : text,
        { yes: 'Got it', onYes: kisa.dock },
      );
    } catch {
      kisa.point(`#${cardId}`, 'Kisa could not answer just now. Try again in a moment.', {
        yes: 'Okay',
        onYes: kisa.dock,
      });
    } finally {
      setBusy(false);
    }
  };
  return (
    <button
      type="button"
      onClick={() => void ask()}
      disabled={busy}
      className="bg-kisa-soft text-kisa-deep hover:bg-kisa-soft/70 inline-flex min-h-11 items-center gap-2 rounded-full pl-2.5 pr-4 text-sm font-semibold disabled:opacity-60"
    >
      <KisaFace size={20} />
      {busy ? 'Asking…' : 'Ask Kisa'}
    </button>
  );
}

/** "Opened 2h ago", on the browser's clock: nothing reads the time during a server render. */
export function OpenedAgo({ at, className }: { at: string; className?: string }) {
  const now = useNow();
  const opened = Date.parse(at);
  if (now === null || !Number.isFinite(opened)) return null;
  const minutes = Math.max(0, Math.round((now - opened) / 60_000));
  const text =
    minutes < 1
      ? 'Opened just now'
      : minutes < 60
        ? `Opened ${minutes}m ago`
        : minutes < 48 * 60
          ? `Opened ${Math.round(minutes / 60)}h ago`
          : `Opened ${Math.round(minutes / 1440)} days ago`;
  return <span className={className}>{text}</span>;
}
