'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import Link from 'next/link';

import { Callout, MoneyText, TradeCard } from '@fortitude/ui';

import { AssetBadge } from '@/components/asset-badge';
import { lossNote } from '@/components/loss-note';
import { PlacedOutcome, WhereItCloses, toCard } from '@/components/trade-card-flow';
import { openSignalCard, placeOrder, readPositions } from '@/lib/api/actions';
import { fetchRupeePrice } from '@/lib/api/browser';
import type { PlacedView, PositionRow } from '@/lib/api/decode/trade';
import { API_SYMBOL } from '@/lib/api/symbols';
import { blockSentence } from '@/lib/block-sentence';
import type { PreviewResponse } from '@/lib/contracts';

/**
 * The trade one of his strategies or rules is asking about, as the ordinary
 * trade card (S13) at the live price.
 *
 * Asking for the card saves one on the server, so it is asked for once, by the
 * page being open in his browser: never by a server render or a prefetch, and
 * not twice when React runs the effect twice. After that only "Refresh the
 * price" asks again. The slide is the ordinary one, `POST /v1/orders` with the
 * card id, where every check runs again.
 *
 * A trade that is gone or not his is the server's sentence and a way back.
 */
type Placement =
  | { state: 'idle' }
  | { state: 'sending' }
  | { state: 'refused'; message: string }
  | {
      state: 'placed';
      placed: PlacedView;
      readBack: PositionRow | null | 'unreadable';
      averagePaise: string | null;
    };

const SECONDARY =
  'rounded-control border-line-strong bg-high hover:bg-hover min-h-11 border px-5 text-sm font-medium disabled:opacity-50';

function BackToAutomate() {
  return (
    <Link
      href="/automate"
      className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-sm font-semibold"
    >
      Back to Automate
    </Link>
  );
}

export function SignalReview({ signalId }: { signalId: string }) {
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [placement, setPlacement] = useState<Placement>({ state: 'idle' });
  const asked = useRef<string | null>(null);

  const load = useCallback(async () => {
    const result = await openSignalCard(signalId);
    setRefreshing(false);
    if (!result.ok) {
      setPreview(null);
      setFailed(result.message);
      return;
    }
    setFailed(null);
    setPlacement({ state: 'idle' });
    setPreview(result.value);
  }, [signalId]);

  useEffect(() => {
    if (asked.current === signalId) return;
    asked.current = signalId;
    void load();
  }, [signalId, load]);

  function refresh() {
    setRefreshing(true);
    void load();
  }

  if (failed !== null) {
    return (
      <div className="flex max-w-xl flex-col gap-3">
        <Callout tone="warning">{failed}</Callout>
        <button type="button" disabled={refreshing} onClick={refresh} className={SECONDARY}>
          {refreshing ? 'One moment…' : 'Try again'}
        </button>
        <BackToAutomate />
      </div>
    );
  }
  if (preview === null) {
    return (
      <p role="status" className="text-fg-3 text-sm">
        Building the card at the live price…
      </p>
    );
  }

  async function place(card: PreviewResponse) {
    if (refreshing || placement.state === 'sending' || placement.state === 'placed') return;
    if (card.cardId === undefined) {
      setPlacement({
        state: 'refused',
        message: 'This card was not saved, so it cannot be placed. Refresh the price.',
      });
      return;
    }
    setPlacement({ state: 'sending' });
    const result = await placeOrder(card.cardId);
    if (!result.ok) {
      setPlacement({ state: 'refused', message: result.message });
      return;
    }
    const symbol = API_SYMBOL[card.instrument];
    const [rows, averagePaise] = await Promise.all([
      readPositions(),
      result.value.averageEntry === null
        ? Promise.resolve(null)
        : fetchRupeePrice(card.instrument, result.value.averageEntry),
    ]);
    setPlacement({
      state: 'placed',
      placed: result.value,
      averagePaise,
      readBack: rows === null ? 'unreadable' : (rows.find((r) => r.symbol === symbol) ?? null),
    });
  }

  const busy = refreshing || placement.state === 'sending';
  return (
    <div className="flex max-w-[460px] flex-col gap-3">
      <TradeCard
        // A fresh card is a new card: its countdown and slide start again.
        key={preview.cardId ?? 'unsaved'}
        card={{ ...toCard(preview, 'manual'), subtitle: 'Suggested by your strategy or rule' }}
        badge={<AssetBadge instrument={preview.instrument} />}
        priceLine={
          <>
            Now <MoneyText paise={preview.entryPaise} whole /> a unit · live prices
          </>
        }
        lossNote={lossNote(preview)}
        beforeSlide={<WhereItCloses preview={preview} />}
        blockReason={blockSentence(preview)}
        pending={refreshing}
        sending={placement.state === 'sending'}
        refusal={placement.state === 'refused' ? placement.message : undefined}
        outcome={
          placement.state === 'placed' ? (
            <PlacedOutcome
              placed={placement.placed}
              readBack={placement.readBack}
              averagePaise={placement.averagePaise}
              preview={preview}
            />
          ) : undefined
        }
        onApprove={() => void place(preview)}
      />
      {placement.state === 'placed' ? null : (
        <button type="button" disabled={busy} onClick={refresh} className={SECONDARY}>
          {refreshing ? 'One moment…' : 'Refresh the price'}
        </button>
      )}
      <BackToAutomate />
    </div>
  );
}
