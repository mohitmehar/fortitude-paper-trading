'use client';

import Link from 'next/link';
import { useState } from 'react';

import { TradeCard, type TradeCardData } from '@fortitude/ui';

import { placeAgentProposal } from '../../lib/api/actions';
import { DemoTradeCard } from '../demo-trade-card';

/**
 * The agent's proposal as the ordinary trade card (S13), with its "Because"
 * amber until he confirms it and the slide behind that.
 *
 * With a `cardId` the slide is real: it sends that id to `POST /v1/orders`, the
 * one order path, where the risk engine runs again before the paper venue. The
 * card shows "placed" only on what the server confirmed, and a refusal as the
 * server's own sentence. Without one (the stand-in build) it is the demo card.
 *
 * Confirm-each, always (Q18): this slide is the only way the agent's idea
 * becomes an order, and there is no path around it.
 */
export function ProposalCard({ card, cardId }: { card: TradeCardData; cardId?: string }) {
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<string | undefined>();
  const [placed, setPlaced] = useState<string | null>(null);

  if (cardId === undefined) return <DemoTradeCard card={card} />;

  async function approve(id: string) {
    setSending(true);
    setRefusal(undefined);
    const result = await placeAgentProposal(id);
    setSending(false);
    if (result.ok) setPlaced(result.value.message);
    else setRefusal(result.message);
  }

  return (
    <TradeCard
      card={card}
      sending={sending}
      refusal={refusal}
      onApprove={() => void approve(cardId)}
      outcome={
        placed === null ? undefined : (
          <div role="status" className="flex flex-col gap-1">
            <p className="text-up font-semibold">{placed}</p>
            <Link href="/positions" className="text-link hover:text-link-hover text-sm">
              See it in your positions
            </Link>
          </div>
        )
      }
    />
  );
}
